"""Local startup regression tests; no Docker daemon, application or database writes."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]


class ScenarioContainerTest(unittest.TestCase):
    def test_initialized_startup_keeps_optional_proxy_scheduler_and_smtp(self):
        for enabled in ['true', 'false']:
            with self.subTest(enabled=enabled), tempfile.TemporaryDirectory(prefix='monarc-startup-') as name:
                directory = Path(name)
                app = directory / 'app'
                (app / 'config/autoload').mkdir(parents=True)
                (app / 'docker').mkdir()
                (app / '.docker-initialized').touch()
                (app / 'docker/smtp.local.php').write_text('<?php return [];')
                job = directory / 'review.cron'
                calls = directory / 'calls'
                shims = directory / 'bin'
                shims.mkdir()
                for command in ['mysqladmin', 'a2enconf', 'a2disconf', 'cron']:
                    script = shims / command
                    script.write_text('#!/bin/sh\necho "$(basename "$0") $*" >> "$MONARC_TEST_CALLS"\n')
                    script.chmod(0o755)
                pgrep = shims / 'pgrep'
                pgrep.write_text('#!/bin/sh\nexit 1\n')
                pgrep.chmod(0o755)
                entrypoint = directory / 'entrypoint.sh'
                entrypoint.write_text((ROOT / 'docker-entrypoint.sh').read_text()
                    .replace('/var/www/html/monarc', str(app))
                    .replace('/etc/cron.d/monarc-scenario-review', str(job)))
                env = {**os.environ, 'PATH': str(shims) + os.pathsep + os.environ['PATH'],
                       'SCENARIO_ENABLED': enabled, 'SCENARIO_REVIEW_SCHEDULER_ENABLED': 'true',
                       'SCENARIO_REVIEW_SCHEDULER_CRON': '15 2 * * *',
                       'SCENARIO_LEGACY_BRIDGE_SERVICE_TOKEN': "test-only-'$token",
                       'APP_ENV': 'development', 'SMTP_HOST': 'mailcatcher',
                       'DBHOST': 'no-database-is-contacted', 'MONARC_TEST_CALLS': str(calls)}
                result = subprocess.run(['bash', str(entrypoint), 'true'], env=env,
                                        text=True, capture_output=True, timeout=15)
                self.assertEqual(0, result.returncode, result.stdout + result.stderr)
                is_frontoffice = (ROOT / 'Dockerfile.dev').exists()
                self.assertEqual(is_frontoffice, (app / 'config/autoload/smtp.local.php').exists())
                self.assertIn(('a2enconf' if enabled == 'true' else 'a2disconf') + ' scenario-ui-proxy',
                              calls.read_text())
                self.assertEqual(is_frontoffice and enabled == 'true', job.exists())
                if job.exists():
                    self.assertIn('/usr/local/bin/php vendor/monarc/frontoffice/bin/console', job.read_text())
                    self.assertNotIn('/usr/bin/php ', job.read_text())

    def test_generated_php_preserves_scenario_secret_bytes(self):
        source = (ROOT / 'docker-entrypoint.sh').read_text()
        php_template = source.split('cat > config/autoload/local.php <<EOF\n', 1)[1].split('\nEOF', 1)[0]
        token = "test-only-'$token\\backslash"
        with tempfile.TemporaryDirectory(prefix='monarc-config-') as name:
            directory = Path(name)
            (directory / 'package.json').write_text('{"version":"test"}')
            script = directory / 'render.sh'
            script.write_text('''#!/bin/bash
set -e
SCENARIO_BRIDGE_TOKEN_PHP=$(php -r 'echo var_export(getenv("SCENARIO_LEGACY_BRIDGE_SERVICE_TOKEN") ?: null, true);')
SCENARIO_ENABLED_PHP=true
CAPTCHA_ENABLED_PHP=false
PUBLIC_HOST_PHP="'http://localhost'"
cat > "$1" <<EOF
''' + php_template + '\nEOF\n')
            target = directory / 'local.php'
            env = {**os.environ, 'SCENARIO_LEGACY_BRIDGE_SERVICE_TOKEN': token,
                   'APP_DIR': str(directory), 'DBHOST': 'db', 'DBUSER_MONARC': 'test',
                   'DBPASSWORD_MONARC': 'test', 'DBNAME_COMMON': 'common',
                   'DBNAME_CLI': 'cli', 'DBNAME_MASTER': 'master'}
            subprocess.run(['bash', str(script), str(target)], env=env, check=True, capture_output=True)
            result = subprocess.run(['php', '-r', '$c=require $argv[1];echo json_encode($c["scenario"]);',
                                     str(target)], env=env, check=True, text=True, capture_output=True)
            config = json.loads(result.stdout)
            self.assertTrue(config['enabled'])
            self.assertEqual(token, config['legacyBridgeServiceToken'])
            self.assertEqual(480, config['sessionTtl'])

    def test_prepared_images_package_the_proxy_without_a_node_runtime(self):
        for name in ['Dockerfile.release', 'Dockerfile.ghcr']:
            source = (ROOT / name).read_text()
            self.assertIn('proxy proxy_http', source)
            self.assertIn('COPY docker/apache/scenario-ui-proxy.conf', source)
            self.assertNotIn('npm install', source)
            self.assertIn('!docker/apache/scenario-ui-proxy.conf',
                          (ROOT / (name + '.dockerignore')).read_text())

    def test_timezone_is_explicit_for_both_sapis(self):
        self.assertIn('date.timezone = UTC', (ROOT / 'docker/php/monarc.ini').read_text())


if __name__ == '__main__':
    unittest.main(verbosity=2)
