param(
    [switch]$KeepStack,
    [ValidateRange(1024, 65534)][int]$GatewayPort = 18150,
    [ValidatePattern('^gymflow-final-verify-[a-f0-9]{8}$')][string]$Project = ('gymflow-final-verify-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
$configuration = @{
    GATEWAY_PORT = [string]$GatewayPort
    CALLBACK_PORT = [string]($GatewayPort + 1)
    APP_WEB_BASE_URL = "http://127.0.0.1:$GatewayPort"
    APP_ENV = 'test'
    PAYMENT_CASH_ENABLED = 'true'
    PAYMENT_SEPAY_ENABLED = 'true'
    PAYMENT_VNPAY_ENABLED = 'false'
    PAYMENT_MOCK_ENABLED = 'true'
    SMTP_HOST = ''
}
$previous = @{}

function Invoke-Checked([string]$Executable, [string[]]$Arguments) {
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Executable failed with exit code $LASTEXITCODE."
    }
}

Push-Location -LiteralPath $repo
try {
    Write-Output "Verification project $project on $($configuration.APP_WEB_BASE_URL)"
    foreach ($entry in $configuration.GetEnumerator()) {
        $previous[$entry.Key] = [Environment]::GetEnvironmentVariable($entry.Key, 'Process')
        [Environment]::SetEnvironmentVariable($entry.Key, $entry.Value, 'Process')
    }

    Invoke-Checked python @('scripts/setup_dev.py')
    Invoke-Checked docker @('compose', '-p', $project, 'up', '-d', '--build', '--wait', '--wait-timeout', '150')
    foreach ($service in @('membership', 'payment', 'booking')) {
        Invoke-Checked docker @('compose', '-p', $project, 'exec', '-T', $service, 'alembic', 'check')
    }
    for ($run = 0; $run -lt 2; $run++) {
        Invoke-Checked docker @('compose', '-p', $project, 'exec', '-T', 'membership', 'python', '-m', 'app.seed')
        Invoke-Checked python @('scripts/demo.py', 'seed-classes')
    }
    Invoke-Checked python @('scripts/demo.py', 'smoke')
    Invoke-Checked python @('scripts/verify_cash.py', '--url', $configuration.APP_WEB_BASE_URL)
    Invoke-Checked python @('scripts/verify_operations.py', '--url', $configuration.APP_WEB_BASE_URL)
    Invoke-Checked python @('-u', 'scripts/verify_recovery.py', '--project', $project)

    $membershipTests = Join-Path $repo 'services/membership/tests'
    $paymentTests = Join-Path $repo 'services/payment/tests'
    Invoke-Checked docker @('run', '--rm', '--mount', "type=bind,source=$membershipTests,target=/app/tests,readonly", 'gymflow-membership', 'sh', '-ec', 'python -m pip install --disable-pip-version-check -q --no-cache-dir --target=/tmp/gymflow-test-deps pytest==8.4.2; PYTHONPATH=/app:/app/tests:/tmp/gymflow-test-deps python -m pytest -q -p no:cacheprovider tests')
    Invoke-Checked docker @('run', '--rm', '--mount', "type=bind,source=$paymentTests,target=/app/tests,readonly", 'gymflow-payment', 'sh', '-ec', 'python -m pip install --disable-pip-version-check -q --no-cache-dir --target=/tmp/gymflow-test-deps pytest==8.4.2; PYTHONPATH=/app:/app/tests:/tmp/gymflow-test-deps python -m pytest -q -p no:cacheprovider tests/test_payment.py tests/test_payment_migrations.py tests/test_reconciliation.py tests/test_sepay.py')

    Invoke-Checked docker @('compose', '-p', $project, 'cp', 'services/payment/tests/test_payment_postgres.py', 'payment:/tmp/gymflow-test-payment.py')
    Invoke-Checked docker @('compose', '-p', $project, 'exec', '-T', 'payment', 'sh', '-ec', 'PAYMENT_TEST_DATABASE_URL=$DATABASE_URL PYTHONPATH=/app python /tmp/gymflow-test-payment.py -v')
    Invoke-Checked docker @('compose', '-p', $project, 'exec', '-T', 'booking', 'mkdir', '-p', '/service/tests')
    Invoke-Checked docker @('compose', '-p', $project, 'cp', 'services/booking/tests/.', 'booking:/service/tests')
    Invoke-Checked docker @('compose', '-p', $project, 'exec', '-T', 'booking', 'sh', '-ec', 'BOOKING_TEST_DATABASE_URL=$DATABASE_URL PYTHONPATH=/service:/service/tests python -m unittest discover -s /service/tests -v')
    Invoke-Checked docker @('compose', '-p', $project, 'exec', '-T', 'gateway', 'caddy', 'validate', '--config', '/etc/caddy/Caddyfile')
    Write-Output 'PASS GymFlow 2.0 release regression'
}
finally {
    try {
        if (!$KeepStack) {
            Invoke-Checked docker @('compose', '-p', $project, 'down')
        }
    }
    finally {
        foreach ($entry in $previous.GetEnumerator()) {
            [Environment]::SetEnvironmentVariable($entry.Key, $entry.Value, 'Process')
        }
        Pop-Location
    }
}
