<?php
require 'vendor/autoload.php';
$file = 'app/Platform/Mcp/Servers/InvoiceShelfServer.php';
$source = file_get_contents($file)."\nrequire_once __DIR__ . '/Extended.php'; require_once __DIR__ . '/Workflow.php';\n";
$key = 'protected array $tools = [';
$source = str_replace($key, $key."\n        PurchaseSuppliers::class, MissingReceipts::class, IntakeOverview::class, AttachReviewedPdf::class, CreatePurchaseSupplier::class, StagePurchase::class, PurchaseQueue::class, PurchaseReview::class, MatchStatement::class, SupplierEdit::class, ExpenseSupplier::class, LinkReviewedDocument::class,", $source, $lists);
if ($lists !== 1 || !file_put_contents($file, $source)) {
    throw new RuntimeException('Unexpected upstream layout');
}
$tools = (new ReflectionClass(App\Platform\Mcp\Servers\InvoiceShelfServer::class))->getDefaultProperties()['tools'];
foreach (array_slice($tools, 0, 12) as $tool) {
    if (!is_subclass_of($tool, App\Platform\Mcp\Tools\McpTool::class)) {
        throw new RuntimeException('Invalid tool');
    }
    echo $tool, PHP_EOL;
}
echo count($tools), ' native tools', PHP_EOL;
