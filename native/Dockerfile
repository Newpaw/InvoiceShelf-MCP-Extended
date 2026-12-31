FROM invoiceshelf/invoiceshelf:3.0.0-alpha.18
WORKDIR /var/www/html
COPY native/Extended.php app/Platform/Mcp/Servers/Extended.php
RUN set -eu; server=app/Platform/Mcp/Servers/InvoiceShelfServer.php; \
    test "$(grep -Fc 'protected array $tools = [' "$server")" = 1; \
    sed -i '/^class InvoiceShelfServer extends Server/i require_once __DIR__ . "/Extended.php";' "$server"; \
    sed -i '/protected array \$tools = \[/a\        PurchaseSuppliers::class, MissingReceipts::class, IntakeOverview::class, AttachReviewedPdf::class,' "$server"; \
    grep -q 'require_once .*Extended.php' "$server"; grep -q 'AttachReviewedPdf::class' "$server"; \
    php -l "$server"; php -l app/Platform/Mcp/Servers/Extended.php; \
    php -r 'require "vendor/autoload.php"; $tools=(new ReflectionClass(App\Platform\Mcp\Servers\InvoiceShelfServer::class))->getDefaultProperties()["tools"]; foreach(array_slice($tools,0,4) as $tool){if(!is_subclass_of($tool,App\Platform\Mcp\Tools\McpTool::class))exit(1); echo $tool,PHP_EOL;}'
