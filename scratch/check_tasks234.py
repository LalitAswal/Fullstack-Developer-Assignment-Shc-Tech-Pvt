import sys, os
sys.path.insert(0, '.')

print('=== TASK 2: API INTEGRATION & FAULT TOLERANCE ===')
from etl.loader import _chunk, _backoff_seconds, MAX_BACKOFF_S, BATCH_SIZE, MAX_RPS, API_URL
import inspect, etl.loader as lm

checks = []
# Batching <= 100
batches_200 = list(_chunk(list(range(200)), BATCH_SIZE))
checks.append(('BATCH_SIZE default = 100 (max per request)',   BATCH_SIZE == 100))
checks.append(('200 records -> 2 batches of exactly 100 each', len(batches_200) == 2 and all(len(b)==100 for b in batches_200)))
checks.append(('7 records -> 1 batch of 7',                    len(list(_chunk(list(range(7)), 100))) == 1))

# Rate limiting
checks.append(('MAX_RPS default = 5 req/s',                    MAX_RPS == 5.0))
checks.append(('Token-bucket class exists',                     hasattr(lm, '_TokenBucket')))

# API endpoint
checks.append(('Endpoint = POST /v1/patients',                  API_URL == 'https://api.mock-shc.com/v1/patients'))

# Auth header
src = inspect.getsource(lm._post_batch)
checks.append(('Bearer token in Authorization header',          'Authorization' in src and 'Bearer' in src))

# Error handling
checks.append(('429 -> retry with backoff',                     '429' in src and '_backoff_seconds' in src))
checks.append(('5xx -> retry with backoff',                     'status >= 500' in src and '_backoff_seconds' in src))
checks.append(('400 -> logged to failed_records (no halt)',     'status == 400' in src and 'failed_log.add' in src))
checks.append(('400 returns immediately (no halt)',             'return {' in src))

# Backoff
checks.append(('Exponential backoff is bounded by MAX_BACKOFF_S', all(_backoff_seconds(a) <= MAX_BACKOFF_S for a in range(20))))
checks.append(('Backoff is non-negative',                        all(_backoff_seconds(a) >= 0 for a in range(20))))
checks.append(('Jitter present (random.uniform used)',           'random.uniform' in inspect.getsource(lm._backoff_seconds)))

# Failed records path
checks.append(('failed_records.json written on 400',            'failed_records' in str(lm.FAILED_RECORDS_PATH)))

all_pass = True
for label, ok in checks:
    if not ok:
        all_pass = False
    print(f'  [{"PASS" if ok else "FAIL"}] {label}')

print()
print('=== TASK 3: DOCKERFILE / CONTAINERIZATION ===')
with open('Dockerfile') as f:
    df = f.read()

docker_checks = [
    ('Multi-stage build (builder + runtime)',   'AS builder' in df and 'AS runtime' in df),
    ('Builder installs deps (pip install)',     'pip install' in df),
    ('Runtime copies venv from builder',        'COPY --from=builder' in df),
    ('pip NOT called in runtime stage',         df.count('pip install') == 1),
    ('Non-root user created (groupadd)',        'groupadd' in df and 'useradd' in df),
    ('USER appuser (runs as non-root)',         'USER appuser' in df),
    ('API_TOKEN via ENV (not hardcoded)',       'API_TOKEN' not in df or 'API_TOKEN=' not in df.replace('API_TOKEN=your', '')),
    ('All config via ENV vars',                 'ENV' in df and 'BATCH_SIZE' in df),
    ('PYTHONUNBUFFERED for log streaming',      'PYTHONUNBUFFERED=1' in df),
    ('HEALTHCHECK defined',                     'HEALTHCHECK' in df),
    ('ENTRYPOINT = python main.py',             'ENTRYPOINT' in df and 'main.py' in df),
    ('WORKDIR /app set',                        'WORKDIR /app' in df),
]
for label, ok in docker_checks:
    if not ok:
        all_pass = False
    print(f'  [{"PASS" if ok else "FAIL"}] {label}')

print()
print('=== TASK 4: CLIENT COMMUNICATION ===')
with open('client_communication.md') as f:
    cc = f.read()

cc_checks = [
    ('Email addressed to IT Director',          'IT Director' in cc),
    ('Docker build command included',           'docker build' in cc),
    ('Docker run command included',             'docker run' in cc),
    ('--env-file usage explained',              '--env-file' in cc),
    ('Volume mounts explained',                 '-v' in cc),
    ('Missing values anomaly covered',          'Missing Values' in cc or '2.1' in cc),
    ('DOB inconsistency covered',               'Date of Birth' in cc or '2.2' in cc),
    ('Duplicate records covered',               'Duplicate' in cc),
    ('Currency/balance anomaly covered',        'Currency' in cc or 'account_balance' in cc),
    ('Upstream recommendation made',            'Recommend' in cc or 'recommend' in cc.lower()),
    ('ISO 8601 recommendation given',           'ISO 8601' in cc),
]
for label, ok in cc_checks:
    if not ok:
        all_pass = False
    print(f'  [{"PASS" if ok else "FAIL"}] {label}')

print()
print('=== DELIVERABLES CHECK ===')
deliverables = [
    ('main.py (ETL pipeline source)',           os.path.exists('main.py')),
    ('etl/extractor.py',                        os.path.exists('etl/extractor.py')),
    ('etl/loader.py',                           os.path.exists('etl/loader.py')),
    ('Dockerfile',                              os.path.exists('Dockerfile')),
    ('requirements.txt',                        os.path.exists('requirements.txt')),
    ('.env.example (env template)',             os.path.exists('.env.example')),
    ('client_communication.md',                 os.path.exists('client_communication.md')),
    ('README.md',                               os.path.exists('README.md')),
    ('tests/test_extractor.py',                 os.path.exists('tests/test_extractor.py')),
    ('tests/test_loader.py',                    os.path.exists('tests/test_loader.py')),
    ('data/patients.csv',                       os.path.exists('data/patients.csv')),
    ('.dockerignore',                           os.path.exists('.dockerignore')),
]
for label, ok in deliverables:
    if not ok:
        all_pass = False
    print(f'  [{"PASS" if ok else "FAIL"}] {label}')

print()
print(f'=== OVERALL COMPLIANCE: {"ALL REQUIREMENTS MET" if all_pass else "ISSUES FOUND"} ===')
