<?php

namespace App\Platform\Mcp\Servers;

use App\Domains\Purchases\Contracts\ExpenseReceiptManager;
use App\Domains\Purchases\Data\PendingExpenseReceipt;
use App\Domains\Purchases\Models\Expense;
use App\Domains\Purchases\Models\Supplier;
use App\Platform\Mcp\McpContext;
use App\Platform\Mcp\Presenters\ExpensePresenter;
use App\Platform\Mcp\Tools\McpTool;
use Illuminate\Contracts\JsonSchema\JsonSchema;
use Illuminate\Support\Facades\Cache;
use Laravel\Mcp\Request;
use Laravel\Mcp\Response;
use Laravel\Mcp\ResponseFactory;
use Laravel\Mcp\Server\Attributes\Description;
use Laravel\Mcp\Server\Attributes\Name;
use Laravel\Mcp\Server\Attributes\Title;
use Laravel\Mcp\Server\Tools\Annotations\IsDestructive;
use Laravel\Mcp\Server\Tools\Annotations\IsIdempotent;
use Laravel\Mcp\Server\Tools\Annotations\IsOpenWorld;
use Laravel\Mcp\Server\Tools\Annotations\IsReadOnly;

trait CompanyPilot
{
    public function shouldRegister(McpContext $context): bool
    {
        $company = (string) $context->company->id;
        if ($company !== (string) env('PURCHASE_PILOT_COMPANY', '')) return false;
        $owner = (int) $context->company->owner_id === (int) $context->user->id;
        $reviewer = in_array((string) $context->user->id, explode(',', (string) env('PURCHASE_REVIEW_USERS', '')), true);
        if (!$owner && !($reviewer && ($this instanceof PurchaseQueue || $this instanceof PurchaseReview
            || $this instanceof MatchStatement || $this instanceof IntakeOverview))) return false;
        return parent::shouldRegister($context);
    }
}

abstract class PurchaseRead extends McpTool
{
    use CompanyPilot;
    protected function ability(McpContext $context): ?array
    {
        return ['viewAny', Expense::class];
    }

    public function schema(JsonSchema $schema): array
    {
        return ['after_id' => $schema->integer()->description('Return IDs above this cursor. Defaults to zero.')];
    }

    protected function cursor(Request $request): int
    {
        $request->validate(['after_id' => ['nullable', 'integer', 'min:0']]);
        return (int) $request->get('after_id');
    }
}

#[Name('purchase_suppliers')]
#[Title('Purchase suppliers')]
#[Description('List up to 50 suppliers of the authorized company. Continue with the last ID.')]
#[IsReadOnly, IsIdempotent, IsDestructive(false), IsOpenWorld(false)]
final class PurchaseSuppliers extends PurchaseRead
{
    protected function ability(McpContext $context): ?array
    {
        return ['viewAny', Supplier::class];
    }

    public function handle(Request $request, McpContext $context): ResponseFactory
    {
        abort_unless($this->shouldRegister($context), 403);
        $rows = Supplier::query()->where('company_id', $context->company->id)
            ->where('id', '>', $this->cursor($request))->orderBy('id')->limit(50)
            ->toBase()->get(['id', 'name', 'enabled', 'payment_terms', 'currency_id'])->all();
        return Response::structured(['suppliers' => $rows]);
    }
}

#[Name('missing_expense_receipts')]
#[Title('Expenses missing receipts')]
#[Description('List up to 50 expenses without attached receipts. Continue with the last ID.')]
#[IsReadOnly, IsIdempotent, IsDestructive(false), IsOpenWorld(false)]
final class MissingReceipts extends PurchaseRead
{
    public function handle(Request $request, McpContext $context): ResponseFactory
    {
        abort_unless($this->shouldRegister($context), 403);
        $rows = Expense::query()->where('company_id', $context->company->id)
            ->where('id', '>', $this->cursor($request))
            ->whereDoesntHave('media', fn ($query) => $query->where('collection_name', 'receipts'))
            ->with(['category', 'customer', 'paymentMethod', 'media'])->orderBy('id')->limit(50)
            ->get()->map(fn ($expense) => ExpensePresenter::summary($expense) + ['currency_id' => (int) $expense->currency_id])->all();
        return Response::structured(['expenses' => $rows]);
    }
}

#[Name('intake_overview')]
#[Title('Review queue totals')]
#[Description('Count staged documents by month and status. Check snapshot age. No raw files or bank data.')]
#[IsReadOnly, IsIdempotent, IsDestructive(false), IsOpenWorld(false)]
final class IntakeOverview extends PurchaseRead
{
    public function schema(JsonSchema $schema): array
    {
        return [];
    }

    public function handle(Request $request, McpContext $context): ResponseFactory
    {
        abort_unless($this->shouldRegister($context), 403);
        $company = (int) $context->company->id;
        $path = "/mnt/intake-summary/$company.json";
        if (!is_readable($path)) {
            return Response::structured(['available' => false]);
        }
        $summary = json_decode(file_get_contents($path), true, 16, JSON_THROW_ON_ERROR);
        abort_unless($summary['company'] === $company, 403);
        return Response::structured(['available' => true, 'generated' => $summary['generated'], 'counts' => $summary['counts']]);
    }
}

#[Name('attach_reviewed_expense_pdf')]
#[Title('Attach confirmed expense PDF')]
#[Description('Attach a verified PDF after explicit confirmation of buyer, expense, gross minor units and currency ID. Never replaces existing receipts.')]
#[IsReadOnly(false), IsIdempotent(false), IsDestructive(true), IsOpenWorld(false)]
final class AttachReviewedPdf extends McpTool
{
    use CompanyPilot;
    protected function writes(): bool
    {
        return true;
    }

    protected function ability(McpContext $context): ?array
    {
        return ['viewAny', Expense::class];
    }

    public function schema(JsonSchema $schema): array
    {
        return [
            'expense_id' => $schema->integer()->required(),
            'currency_id' => $schema->integer()->required(),
            'amount_minor' => $schema->integer()->required(),
            'pdf_base64' => $schema->string()->required(),
        ];
    }

    public function handle(Request $request, McpContext $context): ResponseFactory
    {
        abort_unless($this->shouldRegister($context), 403);
        abort_unless($context->canWrite(), 403);
        $request->validate([
            'expense_id' => ['required','integer','min:1'],
            'currency_id' => ['required','integer','min:1'],
            'amount_minor' => ['required','integer','min:1'],
            'pdf_base64' => ['required','string','max:6666668'],
        ]);
        $bytes = base64_decode($request->get('pdf_base64'), true);
        abort_unless(is_string($bytes) && strlen($bytes) <= 5000000 && str_starts_with($bytes, '%PDF-')
            && str_contains(substr($bytes, -1024), '%%EOF') && (new \finfo(FILEINFO_MIME_TYPE))->buffer($bytes) === 'application/pdf', 422);
        $id = (int) $request->get('expense_id');
        return Cache::lock("mcp-receipt:{$context->company->id}:$id", 90)->block(3, function () use ($context, $request, $bytes, $id) {
            $expense = Expense::query()->where('company_id', $context->company->id)->findOrFail($id);
            $this->authorizeRecord($context, 'update', $expense);
            abort_unless((int) $expense->amount === (int) $request->get('amount_minor')
                && (int) $expense->currency_id === (int) $request->get('currency_id'), 409);
            $manager = app(ExpenseReceiptManager::class);
            if ($manager->first($expense) !== null) {
                return Response::structured(['expense_id' => $id, 'attached' => false, 'reason' => 'receipt_already_exists']);
            }
            $file = tempnam(sys_get_temp_dir(), 'receipt-');
            abort_if($file === false, 500);
            try {
                abort_unless(file_put_contents($file, $bytes) === strlen($bytes), 500);
                $manager->attach($expense, new PendingExpenseReceipt($file, hash('sha256', $bytes).'.pdf'));
                abort_unless($manager->first($expense->refresh()) !== null, 500);
            } finally {
                if (is_file($file)) {
                    unlink($file);
                }
            }
            return Response::structured(['expense_id' => $id, 'attached' => true]);
        });
    }
}

#[Name('create_purchase_supplier')]
#[Title('Create a purchase supplier')]
#[Description('Create a supplier after confirming its name, currency and payment terms. Existing names or tax IDs are refused.')]
#[IsReadOnly(false), IsIdempotent(false), IsDestructive(true), IsOpenWorld(false)]
final class CreatePurchaseSupplier extends McpTool
{
    use CompanyPilot;
    protected function writes(): bool
    {
        return true;
    }

    protected function ability(McpContext $context): ?array
    {
        return ['create', Supplier::class];
    }

    public function schema(JsonSchema $schema): array
    {
        return [
            'name' => $schema->string()->required(),
            'currency' => $schema->string()->required(),
            'payment_terms' => $schema->integer()->required(),
            'tax_id' => $schema->string(),
            'confirm' => $schema->boolean()->required(),
        ];
    }

    public function handle(Request $request, McpContext $context): ResponseFactory
    {
        abort_unless($this->shouldRegister($context), 403);
        abort_unless($context->canWrite() && $context->user->can('create', Supplier::class), 403);
        $request->validate([
            'name' => ['required','string','max:255'],
            'currency' => ['required','string','size:3'],
            'payment_terms' => ['required','integer','between:0,3650'],
            'tax_id' => ['nullable','string','max:255'],
            'confirm' => ['required','accepted'],
        ]);
        $company = (int) $context->company->id;
        $name = trim($request->get('name'));
        $tax = trim((string) $request->get('tax_id'));
        $currency = \App\Domains\Money\Models\Currency::query()->where('code', strtoupper($request->get('currency')))->firstOrFail();
        return Cache::lock("mcp-supplier:$company", 30)->block(3, function () use ($context, $request, $company, $name, $tax, $currency) {
            $normalize = static fn ($value) => mb_strtolower(preg_replace('/\s+/u', '', (string) $value));
            foreach (Supplier::query()->forCompany($company)->select(['name', 'tax_id'])->cursor() as $row) {
                if ($normalize($row->name) === $normalize($name) || ($tax !== '' && $normalize($row->tax_id) === $normalize($tax))) {
                    return Response::structured(['created' => false, 'reason' => 'possible_duplicate']);
                }
            }
            $supplier = app(\App\Domains\Purchases\Application\SupplierService::class)->save(null, $company, $context->user->id, [
                'name' => $name, 'tax_id' => $tax ?: null, 'currency_id' => $currency->id,
                'payment_terms' => (int) $request->get('payment_terms'), 'enabled' => true,
            ]);
            return Response::structured(['created' => true, 'id' => $supplier->id, 'name' => $supplier->name]);
        });
    }
}
