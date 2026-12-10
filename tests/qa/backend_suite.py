"""Run existing unittest loader with machine-readable outcomes, including setup errors."""
import json
import os
from pathlib import Path
import re
from collections import Counter
import subprocess
import sys
import unittest

# These modules exercise calculations, validators, configuration or isolated collaborators.
# Other suites can also contain unit cases. They stay in the complete regression run.
UNIT_MODULES = """
test_ai_evaluation test_ai_golden_sets test_auth_account test_gaze_regressions test_gaze_window
test_grading_options test_local_worker_policy test_proctor_adapters test_question_quality
test_release_configuration test_student_card_field_ocr test_student_card_name test_student_card_matching
test_validation_contract test_face_embeddings.SerializationTests test_face_recognition.CosineTests
test_face_recognition.FacePipelineTests test_face_recognition.ModelLifecycleTests
test_ai_provider.SharedProviderTests test_document_images.MultimodalGenerationTests test_gemini_provider
test_face_phase2.IdentityProtocolTests test_face_phase2.VerificationMetricTests test_identity.FaceImageTests
test_proctor_alerts.TemporalPolicyTests test_question_documents.DocumentContractTests
test_reports_network_errors.ReportTimezoneTests test_student_card_ocr.OCRAdapterTests
test_student_card_layout.CardLayoutTests test_student_card_class.ClassExtractionTests
test_support_assistant.SupportProviderTests test_worker_isolation.BackendGazeBudgetTests
test_academic_lookup_boundaries test_attempt_deadline test_recording_boundaries
""".split()


def unique_tests(suite, seen):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from unique_tests(item, seen)
        else:
            identifier = unittest.TestCase.id(item)
            if identifier not in seen:
                seen.add(identifier)
                yield item


def observe_api():
    """Count completed requests to the actual FastAPI app; retain only route templates."""
    from fastapi.testclient import TestClient
    from app.main import app
    from unittest.mock import patch
    paths = app.openapi()['paths']
    routes = [(path,method.upper()) for path, methods in paths.items() for method in methods]
    routes.extend([('/api/v1/attempts/start','POST'),('/api/v1/attempts/{attempt_id}/answers','POST'),
                   ('/api/v1/answers/{answer_id}/grade','PUT')])
    matchers = [(m,p,re.compile(re.sub(r'\{[^}]+\}', '[^/]+',p)+'$')) for p,m in
                sorted(routes,key=lambda r:(r[0].count('{'),-len(r[0])))]
    counts = Counter()
    send = TestClient.send
    def observed(client, request, *args, **kwargs):
        response = send(client, request, *args, **kwargs)
        if client.app is app:
            for method,path,pattern in matchers:
                if method==request.method and pattern.fullmatch(request.url.path):
                    counts[(method+' '+path,response.status_code)] += 1
                    break
        return response
    return patch.object(TestClient, 'send', observed), counts


class Result(unittest.TextTestResult):
    def record(self, test, status, reason=''):
        with (Path(sys.argv[1]) / 'backend.jsonl').open('a', encoding='utf-8') as output:
            identifier = unittest.TestCase.id(test) if isinstance(test, unittest.TestCase) else str(test)
            output.write(json.dumps(dict(test=identifier, status=status, reason=reason)) + '\n')

    def addSuccess(self, test):
        super().addSuccess(test)
        self.record(test, 'passed')

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.record(test, 'failed', self._exc_info_to_string(err, test))

    def addError(self, test, err):
        super().addError(test, err)
        self.record(test, 'error', self._exc_info_to_string(err, test))

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.record(test, 'skipped', reason)

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err:
            self.record(test, 'failed', self._exc_info_to_string(err, subtest))


if __name__ == '__main__':
    results = Path(sys.argv[1])
    mode = sys.argv[2]
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite()
    # The worker has its own interpreter and dependencies. Its nine cases are recorded individually.
    if mode == 'ocr':
        (results / 'backend.jsonl').write_text('')
        suite = loader.loadTestsFromNames(['tests.test_student_card_ocr.LocalOCRSmoke','tests.test_student_card_class.RealClassEngineTests'])
    elif mode == 'worker-http':
        (results/'backend.jsonl').write_text('')
        suite=loader.loadTestsFromName('tests.test_local_worker_http')
    elif mode == 'migration':
        suite = loader.loadTestsFromName('tests.test_identity_migrations')
    elif mode == 'worker':
        suite = loader.loadTestsFromName('tests.test_gaze_geometry')
    else:
        (results / 'backend.jsonl').write_text('')
        modules = UNIT_MODULES if mode == 'unit' else sorted(p.stem for p in Path('tests').glob('test_*.py'))
        for name in modules:
            if mode=='all' and name=='test_local_worker_http' and os.environ.get('QA_INFERENCE_TEST')=='1':
                # The optional worker uses its own interpreters and shuts down after this one case.
                collected=results.parent/'worker-http'/'backend.jsonl'
                worker=subprocess.run([sys.executable,str(Path(__file__).with_name('worker_test.py'))])
                if collected.exists() and collected.stat().st_size:
                    with (results/'backend.jsonl').open('a',encoding='utf-8') as output:
                        output.write(collected.read_text(encoding='utf-8'))
                else:
                    raise RuntimeError(f'Inference test produced no result (exit {worker.returncode})')
                continue
            if mode == 'all' and name == 'test_identity_migrations':
                # Alembic configures process-wide logging. Use its own process as in deployment.
                migration = subprocess.run([sys.executable,'-m','coverage','run','--source=app',
                    '--data-file',str(results/'.coverage-migrations'),__file__,str(results),'migration'])
                if migration.returncode and not (results/'migration.log').exists():
                    raise RuntimeError('Migration test process did not produce a report')
                continue
            if name == 'test_gaze_geometry' and os.environ.get('QA_WORKER_PYTHON'):
                worker = subprocess.run([os.environ['QA_WORKER_PYTHON'], __file__, str(results), 'worker'])
                if worker.returncode:
                    print('Worker geometry suite returned', worker.returncode)
                continue
            suite.addTests(loader.loadTestsFromName('tests.' + name))
    suite = unittest.TestSuite(unique_tests(suite, set()))
    from contextlib import ExitStack
    with ExitStack() as stack:
        log = stack.enter_context((results / ({'worker':'worker.log','migration':'migration.log'}.get(mode,'backend.log'))).open('w', encoding='utf-8'))
        if mode=='all':
            hook, counts = observe_api()
            stack.enter_context(hook)
        result = unittest.TextTestRunner(stream=log, verbosity=2, resultclass=Result).run(suite)
    if mode=='all':
        (results/'http-observations.json').write_text(json.dumps([dict(operation=op,status=status,requests=n)
            for (op,status),n in sorted(counts.items())],indent=2))
    print(f'Tests run: {result.testsRun}, failures: {len(result.failures)}, errors: {len(result.errors)}, skipped: {len(result.skipped)}')
    outcomes = [json.loads(line)['status'] for line in (results / 'backend.jsonl').read_text(encoding='utf-8').splitlines()]
    sys.exit(not result.wasSuccessful() or (mode=='all' and any(outcome in ('failed', 'error') for outcome in outcomes)))
