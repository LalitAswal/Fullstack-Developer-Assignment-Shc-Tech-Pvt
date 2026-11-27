import sys
sys.path.insert(0, '.')

from etl.extractor import _parse_date, _parse_balance

# Task 1: Date formats from requirement
tests = [
    ('1980-05-15', 'YYYY-MM-DD (ISO)'),
    ('12/31/1992', 'MM/DD/YYYY (US slash)'),
    ('25-04-1975', 'DD-MM-YYYY (EU dash)'),
    ('07/04/1988', 'MM/DD/YYYY ambiguous'),
    ('15-08-1999', 'DD-MM-YYYY heuristic'),
    ('04/25/1975', 'MM/DD/YYYY eu slash variant'),
]
print('=== DATE NORMALIZATION VALIDATION ===')
all_pass = True
for raw, label in tests:
    result = _parse_date(raw, 'TEST')
    ok = result and len(result) == 10 and result[4] == '-' and result[7] == '-'
    status = 'PASS' if ok else 'FAIL'
    if not ok:
        all_pass = False
    print(f'  [{status}] {label:35s}: {raw} -> {result}')

print()
# Task 1: Currency stripping
bal_tests = [
    ('$150.50',   150.50),
    ('€300.00',   300.00),
    ('2,450.75',  2450.75),
    ('$-15.00',   -15.00),
    ('$0.00',     0.00),
    ('1,250.00',  1250.00),
    ('$45.50',    45.50),
]
print('=== BALANCE NORMALIZATION VALIDATION ===')
for raw, expected in bal_tests:
    result = _parse_balance(raw, 'TEST')
    ok = result == expected
    if not ok:
        all_pass = False
    status = 'PASS' if ok else 'FAIL'
    print(f'  [{status}] {raw:12s} -> {result}  (expected {expected})')

print()
print('=== DEDUPLICATION VALIDATION ===')
from etl.extractor import extract
import logging
logging.disable(logging.CRITICAL)   # silence logs for clean output

records = extract('data/patients.csv')
print(f'  Input rows: 9, Output records: {len(records)} (expected: 7)')

pid_map = {r['patient_id']: r for r in records}
p1001 = pid_map['P-1001']
p1003 = pid_map['P-1003']
p1002 = pid_map['P-1002']
p1005 = pid_map['P-1005']
p1006 = pid_map['P-1006']

checks = [
    ('9 rows -> 7 unique records',          len(records) == 7),
    ('P-1001 kept newer email',             p1001['email'] == 'john.doe@newemail.com'),
    ('P-1001 last_modified = 2026-10-05',   '2026-10-05' in str(p1001['last_modified'])),
    ('P-1003 DOB normalised to 1975-04-25', p1003['dob'] == '1975-04-25'),
    ('P-1003 kept newer ts (2026-10-03)',   '2026-10-03' in str(p1003['last_modified'])),
]
for label, ok in checks:
    if not ok:
        all_pass = False
    print(f'  [{"PASS" if ok else "FAIL"}] {label}')

print()
print('=== MISSING VALUES VALIDATION ===')
mv_checks = [
    ('P-1002 email is None',   p1002['email'] is None),
    ('P-1002 phone is None',   p1002['phone'] is None),
    ('P-1005 email is None',   p1005['email'] is None),
    ('P-1006 phone is None',   p1006['phone'] is None),
    ('Record still ingested',  p1002['patient_id'] == 'P-1002'),
]
for label, ok in mv_checks:
    if not ok:
        all_pass = False
    print(f'  [{"PASS" if ok else "FAIL"}] {label}')

print()
print('=== ALL RECORDS (normalised output) ===')
for r in records:
    print(f'  {r["patient_id"]:7s}  dob={r["dob"]}  balance={str(r["account_balance"]):8s}  email={r["email"]}')

print()
print('=== OVERALL TASK 1 RESULT:', 'ALL PASS' if all_pass else 'SOME FAILURES', '===')
