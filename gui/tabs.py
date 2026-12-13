"""The application tabs. Each tab only calls the service layer (app.*): no SQL here."""
from __future__ import annotations

from html import escape as esc

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
                               QTextBrowser, QVBoxLayout, QWidget)

from app.exceptions import RecordLockedError

from .helpers import (ask, confirm, fill_table, guarded, info, load_ui, make_card, make_table,
                      money, page_title, selected_key, set_state)


def button(text: str, handler, enabled: bool = True, kind: str = "") -> QPushButton:
    """kind: '' (normal) | 'primary' | 'danger'"""
    b = QPushButton(text)
    b.setEnabled(enabled)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if kind:
        b.setProperty("kind", kind)
    b.clicked.connect(handler)
    return b


def row_of(*widgets) -> QHBoxLayout:
    layout = QHBoxLayout()
    layout.setSpacing(8)
    for w in widgets:
        layout.addWidget(w)
    layout.addStretch(1)
    return layout


def page_layout(widget: QWidget) -> QVBoxLayout:
    lay = QVBoxLayout(widget)
    lay.setContentsMargins(18, 14, 18, 14)
    lay.setSpacing(10)
    return lay


def group(title: str, *rows) -> QGroupBox:
    """A titled box containing widgets or layouts."""
    box = QGroupBox(title)
    lay = QVBoxLayout(box)
    lay.setSpacing(8)
    for r in rows:
        lay.addWidget(r) if isinstance(r, QWidget) else lay.addLayout(r)
    return box


def show_text(parent, title: str, html: str) -> None:
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.resize(680, 540)
    lay = QVBoxLayout(dialog)
    view = QTextBrowser()
    view.setHtml(html)
    lay.addWidget(view)
    box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    box.rejected.connect(dialog.reject)
    lay.addWidget(box)
    dialog.exec()


def kv_table(pairs: list[tuple[str, str]], columns: int = 2) -> str:
    """Small HTML table of label/value pairs for QTextBrowser."""
    out = "<table cellspacing='4'>"
    for i in range(0, len(pairs), columns):
        out += "<tr>"
        for k, v in pairs[i:i + columns]:
            out += (f"<td style='color:#6B7A90; padding-right:6px'>{esc(k)}</td>"
                    f"<td style='padding-right:28px'><b>{esc(v) if v else '-'}</b></td>")
        out += "</tr>"
    return out + "</table>"


# =========================================================================== Patients
PATIENT_WIDGETS = {
    "first_name": ("lineFirstName", QLineEdit), "last_name": ("lineLastName", QLineEdit),
    "dob": ("lineDob", QLineEdit), "phone": ("linePhone", QLineEdit),
    "email": ("lineEmail", QLineEdit), "address": ("lineAddress", QLineEdit),
    "emergency_contact": ("lineEmergency", QLineEdit),
    "medical_notes": ("textNotes", QPlainTextEdit),
}


def patient_dialog(parent, data: dict | None = None) -> dict | None:
    """Patient form designed in Qt Designer (gui/ui/patient_form.ui)."""
    dialog = load_ui("patient_form.ui", parent)
    widgets = {k: dialog.findChild(cls, name) for k, (name, cls) in PATIENT_WIDGETS.items()}
    for key, widget in widgets.items():
        value = (data or {}).get(key, "") or ""
        if isinstance(widget, QPlainTextEdit):
            widget.setPlainText(value)
        else:
            widget.setText(value)
    box = dialog.findChild(QDialogButtonBox, "buttonBox")
    box.accepted.connect(dialog.accept)
    box.rejected.connect(dialog.reject)
    box.button(QDialogButtonBox.StandardButton.Save).setProperty("kind", "primary")
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    return {k: (w.toPlainText() if isinstance(w, QPlainTextEdit) else w.text()).strip()
            for k, w in widgets.items()}


class PatientsTab(QWidget):
    def __init__(self, session):
        super().__init__()
        self.s = session
        u = session.user
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Search by name or patient ID ...")
        self.search_box.setClearButtonEnabled(True)
        self.search_box.returnPressed.connect(self.refresh)
        self.table = make_table(["Patient ID", "First name", "Last name", "Date of birth", "Phone", "Email"])
        self.table.itemSelectionChanged.connect(self.on_select)
        self.details = QTextBrowser()
        self.lock_label = QLabel("Select a patient to see the record.")
        self.lock_label.setObjectName("lockBanner")
        self.lock_label.setWordWrap(True)
        set_state(self.lock_label, "free")
        self.btn_edit = button("Open for editing (lock)", self.start_editing, u.can("patient.edit"), "primary")
        self.btn_data = button("Edit patient data", self.edit_data, u.can("patient.edit"))
        self.btn_close = button("Close record (release lock)", self.stop_editing, u.can("patient.edit"))

        lay = page_layout(self)
        lay.addWidget(page_title("Patients", "Search, register and open patient records. "
                                             "Anyone can view a record; only one person can edit it at a time."))
        lay.addLayout(row_of(self.search_box, button("Search", self.refresh),
                             button("New patient", self.new_patient, u.can("patient.create"), "primary"),
                             button("Import CSV", self.import_csv, u.can("patient.create"))))
        lay.addWidget(self.table, 2)
        lay.addWidget(group("Selected patient", self.lock_label, self.details,
                            row_of(self.btn_edit, self.btn_data, self.btn_close)), 3)
        session.lock_changed.connect(self.show_details)
        self.refresh()

    @guarded
    def refresh(self):
        rows = self.s.hub.patients.search(self.s.user, self.search_box.text())
        fill_table(self.table, [[r["patient_id"], r["first_name"], r["last_name"], r["dob"], r["phone"],
                                 r["email"]] for r in rows], [r["patient_id"] for r in rows])

    @guarded
    def on_select(self):
        pid = selected_key(self.table)
        if pid and pid != self.s.patient_id:
            self.s.patient_id = pid
            self.s.patient_changed.emit()
        self.show_details()

    def show_details(self, *_):
        hub, u, pid = self.s.hub, self.s.user, self.s.patient_id
        if not pid:
            return
        try:
            p = hub.patients.get(u, pid)
            html = (f"<h2 style='color:#1F3A5F; margin:0'>{esc(p['first_name'])} {esc(p['last_name'])} "
                    f"<span style='color:#6B7A90; font-size:11pt'>&nbsp;{esc(pid)}</span></h2>")
            html += kv_table([("Date of birth", p["dob"]), ("Phone", p["phone"]), ("Email", p["email"]),
                              ("Emergency contact", p["emergency_contact"]), ("Address", p["address"]),
                              ("Record version", str(p["version"]))])
            html += f"<p><b style='color:#1F3A5F'>General medical information</b><br>{esc(p['medical_notes']) or '-'}</p>"
            team = hub.patients.specialists_of(u, pid)
            html += ("<p><b style='color:#1F3A5F'>Care team</b><br>" + (
                "<br>".join(f"{esc(t['specialist'])} <span style='color:#6B7A90'>({esc(t['department'])})</span>"
                            for t in team) or "No specialist yet") + "</p>")
            if u.can("case.view"):
                cases = hub.cases.list_cases(u, pid)
                html += ("<p><b style='color:#1F3A5F'>Cases</b><br>" + (
                    "<br>".join(f"{esc(c['case_id'])} - {esc(c['specialty'])} "
                                f"<span style='color:#6B7A90'>[{esc(c['status'])}]</span>" for c in cases)
                    or "No cases yet") + "</p>")
            self.details.setHtml(html)
            lock = hub.locks.current(pid)
            if lock is None:
                self.lock_label.setText("FREE - this record is open for reading. "
                                        "Click 'Open for editing' to make changes.")
                set_state(self.lock_label, "free")
            elif lock.holder_id == u.user_id:
                self.lock_label.setText(f"EDITING - you hold the lock until {lock.expiry:%H:%M}. "
                                        f"Other users can only read this record.")
                set_state(self.lock_label, "mine")
            else:
                self.lock_label.setText(f"LOCKED by {lock.holder_name} until {lock.expiry:%H:%M}. "
                                        f"You can read this record but not change it.")
                set_state(self.lock_label, "locked")
        except Exception as exc:                        # display problems must not crash the tab
            self.details.setPlainText(str(exc))

    @guarded
    def new_patient(self):
        data = patient_dialog(self)
        if data:
            pid = self.s.hub.patients.create(self.s.user, data)
            info(self, "Patient registered", f"Patient registered with ID {pid}.")
            self.refresh()

    @guarded
    def import_csv(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import patients (CSV)", "", "CSV files (*.csv)")
        if path:
            res = self.s.hub.reports.import_patients(self.s.user, path)
            msg = f"{len(res.created)} patient(s) imported."
            if res.errors:
                msg += "\n\nProblems:\n" + "\n".join(res.errors[:15])
            info(self, "Import finished", msg)
            self.refresh()

    @guarded
    def start_editing(self):
        pid = self.s.patient_id
        if not pid:
            info(self, "No patient", "Select a patient first.")
            return
        if self.s.held_lock and self.s.held_lock != pid:
            self.s.hub.locks.release(self.s.user, self.s.held_lock)   # one open record at a time
        try:
            lock = self.s.hub.locks.acquire(self.s.user, pid)
        except RecordLockedError as exc:
            self.s.held_lock = None
            self.s.lock_changed.emit()
            info(self, "Record in use", str(exc))
            return
        self.s.held_lock = pid
        self.s.lock_changed.emit()
        info(self, "Editing", f"You can now edit this record. The lock expires at {lock.expiry:%H:%M} "
                              f"unless you keep it open or close it.")

    @guarded
    def stop_editing(self):
        if self.s.held_lock:
            self.s.hub.locks.release(self.s.user, self.s.held_lock)
            self.s.held_lock = None
            self.s.lock_changed.emit()

    @guarded
    def edit_data(self):
        pid = self.s.patient_id
        if not pid:
            return
        if not self.s.editing_current:
            info(self, "Not editing", "Click 'Open for editing (lock)' first.")
            return
        current = self.s.hub.patients.get(self.s.user, pid)
        changes = patient_dialog(self, current)
        if changes:
            self.s.hub.patients.update(self.s.user, pid, changes, current["version"])
            self.refresh()
            self.s.patient_changed.emit()
            self.show_details()


# =========================================================================== Cases
class CasesTab(QWidget):
    def __init__(self, session):
        super().__init__()
        self.s = session
        u = session.user
        sp = u.is_specialist
        self.hint = QLabel("Select a patient on the Patients tab.")
        self.hint.setObjectName("lockBanner")
        set_state(self.hint, "free")
        self.table = make_table(["Case", "Specialty", "Specialist", "Status", "Audit", "Diagnosis",
                                 "Estimate", "Actual"])
        lay = page_layout(self)
        lay.addWidget(page_title("Cases", "Each specialist keeps a separate case per specialty. "
                                          "Clinical details are visible only to the responsible specialist."))
        lay.addWidget(self.hint)
        lay.addWidget(self.table, 1)
        lay.addWidget(group(
            "Clinical work (needs the edit lock)",
            row_of(button("New case", self.new_case, sp, "primary"),
                   button("Clinical form", self.clinical_form, sp),
                   button("Progress note", self.progress_note, sp),
                   button("Treatment plan + estimate", self.treatment_plan, sp),
                   button("Attach file", self.attach, sp))))
        lay.addWidget(group(
            "Costs and completion",
            row_of(button("Record actual cost", self.actual_cost, sp),
                   button("Complete case", self.complete, sp, "primary"),
                   button("View case details", self.details, sp),
                   button("Refresh", self.refresh))))
        session.patient_changed.connect(self.refresh)
        session.lock_changed.connect(self.refresh)

    def _case(self) -> str | None:
        case_id = selected_key(self.table)
        if not case_id:
            info(self, "No case", "Select a case in the table first.")
        return case_id

    @guarded
    def refresh(self):
        pid = self.s.patient_id
        if not pid:
            return
        if self.s.editing_current:
            self.hint.setText(f"Patient {pid} - you hold the edit lock, so you can change cases.")
            set_state(self.hint, "mine")
        else:
            self.hint.setText(f"Patient {pid} - read-only. Open the record for editing on the Patients tab to change cases.")
            set_state(self.hint, "free")
        hub, u = self.s.hub, self.s.user
        rows, keys = [], []
        for c in hub.cases.list_cases(u, pid):
            try:
                f = hub.finance.case_summary(u, c["case_id"])
                est, act = money(f["estimate"]), money(f["actual"])
            except Exception:                           # not allowed to see this case's money
                est = act = "-"
            rows.append([c["case_id"], c["specialty"], c["specialist"], c["status"], c["audit_status"],
                         c["diagnosis"], est, act])
            keys.append(c["case_id"])
        fill_table(self.table, rows, keys)

    @guarded
    def new_case(self):
        if not self.s.patient_id:
            return
        v = ask(self, "New case", [{"key": "diagnosis", "label": "Initial diagnosis", "kind": "text"}])
        if v is not None:
            case_id = self.s.hub.cases.create_case(self.s.user, self.s.patient_id, v["diagnosis"])
            info(self, "Case created", f"Case {case_id} created.")
            self.refresh()

    @guarded
    def clinical_form(self):
        case_id = self._case()
        if not case_id:
            return
        form = self.s.hub.cases.form_for_case(self.s.user, case_id)
        fields = []
        for f in form.fields():
            label = f.label + (" *" if f.required else "")
            if f.kind == "choice":
                choices = ([""] if not f.required else []) + list(f.choices)
                fields.append({"key": f.name, "label": label, "kind": "choice", "choices": choices})
            else:
                fields.append({"key": f.name, "label": label,
                               "kind": "multiline" if f.kind == "multiline" else "text"})
        fields.append({"key": "_observations", "label": "Clinical observations", "kind": "multiline"})
        v = ask(self, form.title, fields)
        if v is not None:
            obs = v.pop("_observations")
            self.s.hub.cases.add_clinical_record(self.s.user, case_id, v, obs)
            info(self, "Saved", "Clinical record saved.")

    @guarded
    def progress_note(self):
        case_id = self._case()
        if case_id:
            v = ask(self, "Progress note", [{"key": "note", "label": "Note", "kind": "multiline"}])
            if v is not None:
                self.s.hub.cases.add_progress_note(self.s.user, case_id, v["note"])

    @guarded
    def treatment_plan(self):
        case_id = self._case()
        if not case_id:
            return
        v = ask(self, "Treatment plan", [
            {"key": "procedures", "label": "Procedures (one per line)", "kind": "multiline"},
            {"key": "sessions", "label": "Sessions", "kind": "int", "min": 1, "default": 1},
            {"key": "cost", "label": "Estimated cost (EUR)", "kind": "text"}])
        if v is not None:
            _, warnings = self.s.hub.cases.add_treatment_plan(
                self.s.user, case_id, v["procedures"].splitlines(), v["sessions"], v["cost"])
            info(self, "Estimate saved", "Treatment plan saved and sent for approval."
                 + ("\n\nWARNING:\n" + "\n".join(warnings) if warnings else ""))
            self.refresh()

    @guarded
    def attach(self):
        case_id = self._case()
        if not case_id:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Attach image or document", "",
                                              "Images and documents (*.png *.jpg *.jpeg *.pdf *.txt *.dcm)")
        if path:
            v = ask(self, "Description", [{"key": "d", "label": "Description", "kind": "text"}])
            if v is not None:
                self.s.hub.cases.add_attachment(self.s.user, case_id, path, v["d"])
                info(self, "Attached", "File attached to the case.")

    @guarded
    def actual_cost(self):
        case_id = self._case()
        if not case_id:
            return
        v = ask(self, "Actual cost", [{"key": "amount", "label": "Amount (EUR)", "kind": "text"},
                                      {"key": "note", "label": "Note", "kind": "text"}])
        if v is not None:
            r = self.s.hub.finance.record_actual_cost(self.s.user, case_id, v["amount"], v["note"])
            msg = (f"Actual cost total: {money(r.case_actual_total)}\nEstimate: {money(r.case_estimate)}\n"
                   f"Difference: {money(r.variance)}")
            if r.warnings:
                msg += "\n\nWARNING:\n" + "\n".join(r.warnings)
            info(self, "Cost recorded", msg)
            self.refresh()

    @guarded
    def complete(self):
        case_id = self._case()
        if not case_id:
            return
        v = ask(self, "Complete case", [{"key": "note", "label": "Explain any difference between "
                                         "estimate and actual cost", "kind": "multiline"}])
        if v is not None:
            self.s.hub.cases.complete_case(self.s.user, case_id, v["note"])
            info(self, "Completed", "Case marked as completed and submitted for financial audit.")
            self.refresh()

    @guarded
    def details(self):
        case_id = self._case()
        if not case_id:
            return
        d = self.s.hub.cases.get_detail(self.s.user, case_id)
        c = d["case"]
        html = (f"<h2 style='color:#1F3A5F'>{esc(case_id)}</h2>"
                + kv_table([("Diagnosis", c["diagnosis"]), ("Status", c["status"]),
                            ("Audit", c["audit_status"]), ("Opened", c["opened_on"])]))
        for r in d["records"]:
            html += f"<h4 style='color:#1F3A5F'>{esc(r['kind'])} record - {esc(r['created_on'])}</h4>"
            html += "".join(f"<b>{esc(k)}</b>: {esc(str(v))}<br>" for k, v in r["data"].items())
            html += f"<i>{esc(r['observations'])}</i>"
        for p in d["plans"]:
            html += (f"<h4 style='color:#1F3A5F'>Treatment plan #{p['plan_id']}</h4>{esc(p['procedures'])}<br>"
                     f"Sessions: {p['sessions']} | Estimate: {money(p['estimated_cost'])} | {esc(p['approval_status'])}")
        for a in d["attachments"]:
            html += f"<br>Attachment: {esc(a['file_path'])} ({esc(a['description'])})"
        show_text(self, f"Case {case_id}", html)


# =========================================================================== Appointments
class AppointmentsTab(QWidget):
    STATUSES = ["Pending", "Confirmed", "Completed", "Cancelled", "Missed"]

    def __init__(self, session):
        super().__init__()
        self.s = session
        u = session.user
        mg = u.can("appointment.manage")
        self.day = QLineEdit()
        self.day.setPlaceholderText("Day filter YYYY-MM-DD (optional)")
        self.day.setClearButtonEnabled(True)
        self.only_patient = QCheckBox("Only selected patient")
        self.table = make_table(["ID", "Patient", "Specialist", "Department", "Start", "Min", "Type",
                                 "Status", "Room"])
        lay = page_layout(self)
        lay.addWidget(page_title("Appointments", "Schedule visits, avoid double-booking and send reminders."
                                 if mg else "Your upcoming appointments."))
        lay.addLayout(row_of(self.day, self.only_patient, button("Refresh", self.refresh)))
        lay.addWidget(self.table, 1)
        lay.addWidget(group("Actions", row_of(
            button("Schedule", self.schedule, mg, "primary"), button("Reschedule", self.reschedule, mg),
            button("Set status", self.set_status, mg), button("Cancel appointment", self.cancel, mg, "danger"),
            button("Send due reminders", self.send_reminders, u.can("reminder.manage")))))
        session.patient_changed.connect(self.refresh)
        self.refresh()

    @guarded
    def refresh(self):
        pid = self.s.patient_id if self.only_patient.isChecked() else None
        rows = self.s.hub.appointments.list(self.s.user, pid, self.day.text().strip() or None)
        fill_table(self.table, [[r["appointment_id"], r["patient"], r["specialist"], r["department"],
                                 r["start_time"][:16], r["duration_min"], r["appt_type"], r["status"],
                                 r["room"] or ""] for r in rows], [r["appointment_id"] for r in rows])

    @guarded
    def schedule(self):
        if not self.s.patient_id:
            info(self, "No patient", "Select a patient on the Patients tab first.")
            return
        specs = [(f"{x['full_name']} - {x['specialty']}", x["specialist_id"])
                 for x in self.s.hub.auth.list_specialists()]
        v = ask(self, f"Schedule appointment for {self.s.patient_id}", [
            {"key": "spec", "label": "Specialist", "kind": "choice", "choices": specs},
            {"key": "start", "label": "Date and time", "kind": "datetime"},
            {"key": "dur", "label": "Duration (minutes)", "kind": "int", "min": 5, "max": 480, "default": 30},
            {"key": "type", "label": "Appointment type", "kind": "text", "default": "Consultation"},
            {"key": "room", "label": "Room (optional)", "kind": "text"},
            {"key": "offset", "label": "Reminder before (minutes)", "kind": "int", "min": 0,
             "max": 100000, "default": 1440},
            {"key": "channel", "label": "Reminder channel", "kind": "choice",
             "choices": [("E-mail", "EMAIL"), ("Message", "MESSAGE")]}])
        if v is not None:
            a = self.s.hub.appointments.schedule(self.s.user, self.s.patient_id, v["spec"], v["start"],
                                                 v["dur"], v["type"], v["offset"], v["channel"], v["room"])
            info(self, "Scheduled", f"Appointment {a} created.")
            self.refresh()

    def _appt(self):
        a = selected_key(self.table)
        if not a:
            info(self, "No appointment", "Select an appointment first.")
        return a

    @guarded
    def reschedule(self):
        a = self._appt()
        if a:
            v = ask(self, f"Reschedule {a}", [{"key": "start", "label": "New date and time", "kind": "datetime"}])
            if v is not None:
                self.s.hub.appointments.reschedule(self.s.user, a, v["start"])
                self.refresh()

    @guarded
    def set_status(self):
        a = self._appt()
        if a:
            v = ask(self, f"Status of {a}", [{"key": "status", "label": "Status", "kind": "choice",
                                              "choices": self.STATUSES}])
            if v is not None:
                self.s.hub.appointments.set_status(self.s.user, a, v["status"])
                self.refresh()

    @guarded
    def cancel(self):
        a = self._appt()
        if a and confirm(self, "Cancel", f"Cancel appointment {a}?"):
            self.s.hub.appointments.cancel(self.s.user, a)
            self.refresh()

    @guarded
    def send_reminders(self):
        c = self.s.hub.reminders.send_due(self.s.user)
        info(self, "Reminders", f"Sent: {c['sent']}   Will retry: {c['retry']}   Failed: {c['failed']}   "
                                f"Cancelled: {c['cancelled']}\n(Messages are written to data/notifications.log "
                                f"by the mock notifier.)")


# =========================================================================== Finance
class FinanceTab(QWidget):
    CARDS = [("budget", "Approved budget"), ("total_estimated", "Estimated"), ("total_actual", "Actual cost"),
             ("remaining_budget", "Budget remaining"), ("invoiced", "Invoiced"), ("paid", "Paid"),
             ("outstanding", "Outstanding")]

    def __init__(self, session):
        super().__init__()
        self.s = session
        u = session.user
        self.warn = QLabel("")
        self.warn.setObjectName("warnBanner")
        self.warn.setWordWrap(True)
        self.warn.hide()
        self.hint = QLabel("Select a patient on the Patients tab to see the budget and costs.")
        self.hint.setObjectName("hint")
        self.card_values = {}
        cards = QHBoxLayout()
        cards.setSpacing(10)
        for key, title in self.CARDS:
            frame, value = make_card(title)
            self.card_values[key] = value
            cards.addWidget(frame)
        self.table = make_table(["Case", "Status", "Audit", "Estimate", "Actual", "Difference", "Invoiced",
                                 "Paid", "Outstanding"])
        self.pay_table = make_table(["Payment", "Case", "Specialist", "Basis", "Rule", "Amount", "Status",
                                     "Reference"])
        lay = page_layout(self)
        lay.addWidget(page_title("Budget & Finance", "Estimates, actual costs, audit and specialist payments."))
        lay.addWidget(self.hint)
        lay.addLayout(cards)
        lay.addWidget(self.warn)
        lay.addWidget(self.table, 2)
        lay.addWidget(group("Budget, approval and audit", row_of(
            button("Set patient budget", self.set_budget, u.can("budget.manage")),
            button("Approve / reject estimates", self.approve, u.can("estimate.approve"), "primary"),
            button("Audit selected case", self.audit_case, u.can("audit.case"), "primary"),
            button("Record invoice", self.invoice, u.can("payment.record")),
            button("Record payment", self.payment, u.can("payment.record")))))
        if u.can("payment.calculate"):
            lay.addWidget(group("Specialist payments", self.pay_table, row_of(
                button("Calculate payment (selected case)", self.calculate, True, "primary"),
                button("Mark selected payment as paid", self.mark_paid))), 2)
        lay.addWidget(group("Reports (CSV)", row_of(
            button("Patient summary", self.export_summary, u.can("report.generate")),
            button("Specialist payments", self.export_payments, u.can("report.generate")),
            button("Cases", self.export_cases, u.can("report.generate")),
            button("Appointments", self.export_appts, u.can("report.generate")))))
        session.patient_changed.connect(self.refresh)
        self.refresh()

    @guarded
    def refresh(self):
        hub, u, pid = self.s.hub, self.s.user, self.s.patient_id
        if u.can("payment.calculate"):
            pays = hub.payments.list_payments(u)
            fill_table(self.pay_table, [[p["payment_id"], p["case_id"], p["specialist"], money(p["basis_amount"]),
                                         f"{p['rule_type']} {p['rate']:g}", money(p["amount"]), p["status"],
                                         p["reference"]] for p in pays], [p["payment_id"] for p in pays])
        if not pid:
            return
        s = hub.finance.patient_summary(u, pid)
        self.hint.setText(f"Patient {pid}")
        for key, label in self.card_values.items():
            label.setText(money(s[key]))
        self.card_values["outstanding"].setObjectName("cardValueBad" if s["outstanding"] > 0 else "cardValue")
        self.card_values["outstanding"].style().unpolish(self.card_values["outstanding"])
        self.card_values["outstanding"].style().polish(self.card_values["outstanding"])
        if s["warnings"]:
            self.warn.setText("WARNING: " + " ".join(s["warnings"]))
            self.warn.show()
        else:
            self.warn.hide()
        fill_table(self.table, [[c["case_id"], c["status"], c["audit_status"], money(c["estimate"]),
                                 money(c["actual"]), money(c["variance"]), money(c["invoiced"]),
                                 money(c["paid"]), money(c["outstanding"])] for c in s["cases"]],
                   [c["case_id"] for c in s["cases"]])

    def _case(self):
        c = selected_key(self.table)
        if not c:
            info(self, "No case", "Select a case in the table first.")
        return c

    @guarded
    def set_budget(self):
        if not self.s.patient_id:
            return
        v = ask(self, "Patient budget", [{"key": "amount", "label": "Approved budget (EUR)", "kind": "text"},
                                         {"key": "note", "label": "Note", "kind": "text"}])
        if v is not None:
            self.s.hub.finance.set_budget(self.s.user, self.s.patient_id, v["amount"], v["note"])
            self.refresh()

    @guarded
    def approve(self):
        plans = self.s.hub.cases.pending_plans(self.s.user)
        if not plans:
            info(self, "Estimates", "There are no estimates waiting for approval.")
            return
        choices = [(f"{p['case_id']} ({p['patient_id']}): {p['procedures']} - {money(p['estimated_cost'])}",
                    p["plan_id"]) for p in plans]
        v = ask(self, "Approve or reject an estimate", [
            {"key": "plan", "label": "Estimate", "kind": "choice", "choices": choices},
            {"key": "decision", "label": "Decision", "kind": "choice",
             "choices": [("Approve", True), ("Reject", False)]}])
        if v is not None:
            self.s.hub.cases.approve_plan(self.s.user, v["plan"], v["decision"])
            self.refresh()

    @guarded
    def audit_case(self):
        c = self._case()
        if c:
            v = ask(self, f"Audit {c}", [
                {"key": "ok", "label": "Decision", "kind": "choice",
                 "choices": [("Approve costs", True), ("Reject costs", False)]},
                {"key": "note", "label": "Note", "kind": "text"}])
            if v is not None:
                self.s.hub.finance.audit_case(self.s.user, c, v["ok"], v["note"])
                self.refresh()

    @guarded
    def invoice(self):
        c = self._case()
        if c:
            v = ask(self, f"Invoice for {c}", [{"key": "a", "label": "Amount (EUR)", "kind": "text"},
                                               {"key": "r", "label": "Reference", "kind": "text"}])
            if v is not None:
                self.s.hub.finance.record_invoice(self.s.user, c, v["a"], v["r"])
                self.refresh()

    @guarded
    def payment(self):
        c = self._case()
        if c:
            v = ask(self, f"Payment received for {c}", [{"key": "a", "label": "Amount (EUR)", "kind": "text"},
                                                        {"key": "r", "label": "Reference", "kind": "text"}])
            if v is not None:
                self.s.hub.finance.record_payment(self.s.user, c, v["a"], v["r"])
                self.refresh()

    @guarded
    def calculate(self):
        c = self._case()
        if c:
            r = self.s.hub.payments.calculate(self.s.user, c)
            info(self, "Specialist payment", f"Case {c}: {money(r['amount'])} EUR\n"
                                              f"Basis {money(r['basis'])} - rule: {r['rule']}")
            self.refresh()

    @guarded
    def mark_paid(self):
        pid = selected_key(self.pay_table)
        if not pid:
            info(self, "No payment", "Select a payment in the payments table.")
            return
        v = ask(self, "Mark payment as paid", [{"key": "ref", "label": "Payment reference", "kind": "text"}])
        if v is not None:
            self.s.hub.payments.mark_paid(self.s.user, pid, v["ref"])
            self.refresh()

    def _save_path(self, default: str) -> str:
        path, _ = QFileDialog.getSaveFileName(self, "Save report", default, "CSV files (*.csv)")
        return path

    @guarded
    def export_summary(self):
        if self.s.patient_id and (p := self._save_path(f"{self.s.patient_id}_summary.csv")):
            self.s.hub.reports.export_patient_summary(self.s.user, self.s.patient_id, p)
            info(self, "Exported", f"Saved {p}")

    @guarded
    def export_payments(self):
        if p := self._save_path("specialist_payments.csv"):
            self.s.hub.reports.export_payments(self.s.user, p)
            info(self, "Exported", f"Saved {p}")

    @guarded
    def export_cases(self):
        if p := self._save_path("cases.csv"):
            self.s.hub.reports.export_cases(self.s.user, p)
            info(self, "Exported", f"Saved {p}")

    @guarded
    def export_appts(self):
        if p := self._save_path("appointments.csv"):
            self.s.hub.reports.export_appointments(self.s.user, p)
            info(self, "Exported", f"Saved {p}")


# =========================================================================== Administration
class AdminTab(QWidget):
    ROLES = [("Receptionist / Administrator", "RECEPTIONIST"), ("Dentist", "DENTIST"),
             ("Podiatrist", "PODIATRIST"), ("Other specialist", "OTHER_SPECIALIST"),
             ("Finance / Accountant", "FINANCE"), ("System administrator", "SYSADMIN")]

    def __init__(self, session):
        super().__init__()
        self.s = session
        self.table = make_table(["ID", "Username", "Full name", "Role", "Active"])
        self.spec_table = make_table(["Specialist", "Department", "Payment rule", "Value"])
        lay = page_layout(self)
        lay.addWidget(page_title("Administration", "User accounts, specialties and system settings."))
        lay.addWidget(group("User accounts", self.table, row_of(
            button("Add user", self.add_user, True, "primary"),
            button("Enable / disable selected", self.toggle, True, "danger"),
            button("Edit-lock timeout ...", self.timeout))), 1)
        lay.addWidget(group("Specialists and payment rules", self.spec_table, row_of(
            button("Change payment rule", self.change_rule),
            button("Add specialty", self.add_specialty), button("Refresh", self.refresh))), 1)
        self.refresh()

    @guarded
    def refresh(self):
        hub, u = self.s.hub, self.s.user
        users = hub.auth.list_users(u)
        fill_table(self.table, [[x["user_id"], x["username"], x["full_name"], x["role"],
                                 "yes" if x["active"] else "NO"] for x in users], [x["user_id"] for x in users])
        sp = hub.auth.list_specialists()
        fill_table(self.spec_table, [[x["full_name"], x["specialty"], x["rule_type"], x["rule_value"]] for x in sp],
                   [x["specialist_id"] for x in sp])

    @guarded
    def add_user(self):
        specs = [(x["name"], x["specialty_id"]) for x in self.s.hub.auth.list_specialties()]
        v = ask(self, "New user", [
            {"key": "username", "label": "Username", "kind": "text"},
            {"key": "name", "label": "Full name", "kind": "text"},
            {"key": "role", "label": "Role", "kind": "choice", "choices": self.ROLES},
            {"key": "specialty", "label": "Specialty (specialists only)", "kind": "choice", "choices": specs},
            {"key": "pw", "label": "Password (8+ chars, letters and digits)", "kind": "password"}])
        if v is not None:
            self.s.hub.auth.create_user(self.s.user, v["username"], v["name"], v["role"], v["pw"],
                                        specialty_id=v["specialty"])
            self.refresh()

    @guarded
    def toggle(self):
        uid = selected_key(self.table)
        if uid:
            row = self.table.currentRow()
            active = self.table.item(row, 4).text() == "yes"
            self.s.hub.auth.set_active(self.s.user, uid, not active)
            self.refresh()

    @guarded
    def timeout(self):
        current = self.s.hub.locks.timeout_minutes()
        v = ask(self, "Edit-lock timeout", [{"key": "m", "label": "Minutes before an abandoned lock expires",
                                             "kind": "int", "min": 1, "max": 240, "default": current}])
        if v is not None:
            self.s.hub.locks.set_timeout(self.s.user, v["m"])
            info(self, "Saved", f"Lock timeout set to {v['m']} minutes.")

    @guarded
    def change_rule(self):
        sid = selected_key(self.spec_table)
        if not sid:
            info(self, "No specialist", "Select a specialist first.")
            return
        v = ask(self, "Payment rule", [
            {"key": "t", "label": "Rule", "kind": "choice",
             "choices": [("Percentage of actual cost", "PERCENTAGE"), ("Fixed fee per procedure", "FIXED_FEE")]},
            {"key": "val", "label": "Percentage (0-100) or fee (EUR)", "kind": "text", "default": "60"}])
        if v is not None:
            self.s.hub.auth.set_payment_rule(self.s.user, sid, v["t"], float(v["val"].replace(",", ".")))
            self.refresh()

    @guarded
    def add_specialty(self):
        from app.forms import FORMS
        v = ask(self, "New specialty", [
            {"key": "code", "label": "Code (e.g. CAR)", "kind": "text"},
            {"key": "name", "label": "Name", "kind": "text"},
            {"key": "tpl", "label": "Clinical form template", "kind": "choice",
             "choices": [(f.title, k) for k, f in FORMS.items()]}])
        if v is not None:
            self.s.hub.auth.create_specialty(self.s.user, v["code"], v["name"], v["tpl"])
            info(self, "Created", "Specialty created. Now add a specialist user for it.")


class AuditTab(QWidget):
    def __init__(self, session):
        super().__init__()
        self.s = session
        self.entity = QLineEdit()
        self.entity.setPlaceholderText("Filter by entity (patient, case, payment, budget ...)")
        self.entity.setClearButtonEnabled(True)
        self.entity.returnPressed.connect(self.refresh)
        self.table = make_table(["#", "Time", "User", "Entity", "ID", "Action", "Old value", "New value"])
        lay = page_layout(self)
        lay.addWidget(page_title("Audit log", "Who changed what, and when. Records are never edited or deleted."))
        lay.addLayout(row_of(self.entity, button("Refresh", self.refresh)))
        lay.addWidget(self.table, 1)
        self.refresh()

    @guarded
    def refresh(self):
        rows = self.s.hub.audit.entries(self.s.user, self.entity.text().strip() or None)
        fill_table(self.table, [[r["audit_id"], r["ts"], r["user_name"], r["entity"], r["entity_id"],
                                 r["action"], r["old_value"] or "", r["new_value"] or ""] for r in rows])
