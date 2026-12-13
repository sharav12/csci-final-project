# Medical Center Management System

Python / SQLite / PySide6 desktop application for a multi-specialty medical center
(dentistry, podiatry, other specialists). Educational project - all data is fictional.

## Run
```
pip install -r requirements.txt
python main.py            # GUI (creates data/medical_center.db + demo data on first start)
python demo_concurrency.py   # console demo of the concurrent-edit protection (no GUI needed)
python -m pytest             # unit tests (95 tests)
```
Demo users (password for all: `Medical2026`): `sysadmin`, `reception`, `dr.brown` (dentist),
`dr.wilson` (podiatrist), `dr.green` (other specialist), `finance`.

## Architecture
```
app/                 business logic - no GUI code, fully unit-tested
  models.py          User (abstract) -> Receptionist, FinanceUser, SystemAdmin, Specialist(abstract) -> Dentist, Podiatrist, OtherSpecialist
  forms.py           SpecialtyForm (abstract) -> DentalForm, PodiatryForm, GeneralForm  (specialty-specific clinical sheets)
  database.py        SQLite schema (15 related tables), transactions, constraints
  services/          auth, patients, locking, cases, finance, payments (PaymentRule strategy), appointments (Notifier interface), reports (CSV I/O), audit
  exceptions.py      custom exception hierarchy
gui/                 PySide6 GUI (login.ui + patient_form.ui designed for Qt Designer, other dialogs built in code)
tests/               pytest suite
docs/diagrams/       use-case diagram, interaction flow, method flowcharts
```
## How the brief's requirements are met
| Requirement | Where |
|---|---|
| One user edits a record at a time (DB-enforced, timeout, no overwrite) | `services/locking.py` (BEGIN IMMEDIATE + lease), `PatientService.update` (lock + version check); tests in `tests/test_patients_and_locking.py` incl. a multi-thread race |
| Read-only viewing while locked | **Allowed** (design decision): viewing never needs the lock, only changes do |
| Specialty-specific forms | `forms.py`, chosen automatically from the case's specialty |
| Estimates vs actual costs, budget warnings | `services/finance.py` (`treatment_plans` vs `financial_transactions`) |
| Specialist payments, configurable rules | `services/payments.py` (percentage or fixed fee; only completed + audited cases) |
| Audit trail | `services/audit.py`, table `audit_log` |
| Role-based access | permissions per role class in `models.py`, checked in every service |
| Reminders | `services/appointments.py` (mock notifier writes to `data/notifications.log`) |
| File I/O | attachments copied per case; CSV import of patients; CSV export of reports |
| Exception handling | custom exceptions; GUI shows friendly messages (`gui/helpers.py: guarded`) |

## Known limitations
* Real e-mail/SMS and real payment transfer are out of scope (mock notifier; payments are calculated and recorded only).
* Room scheduling is a simple room-name conflict check.
* Passwords use PBKDF2; there is no account lockout or session timeout.
* **The PySide6 GUI was written without being able to launch Qt** (no display/Qt in the build environment). Its code compiles and every tab was smoke-tested against the real services with a stubbed Qt, but the first real run may need small fixes. All business logic is covered by the 95 passing tests and `demo_concurrency.py`.
