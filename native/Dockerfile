FROM invoiceshelf/invoiceshelf:3.0.0-alpha.18
WORKDIR /var/www/html
USER root
COPY native/Extended.php app/Platform/Mcp/Servers/Extended.php
COPY native/Workflow.php app/Platform/Mcp/Servers/Workflow.php
COPY native/install.php /tmp/install.php
RUN php -l app/Platform/Mcp/Servers/Extended.php && php /tmp/install.php && rm /tmp/install.php
USER www-data
