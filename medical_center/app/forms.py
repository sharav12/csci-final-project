"""Specialty-specific clinical forms.

Each specialty has a SpecialtyForm subclass that declares its own fields and
validation. The GUI builds the form dynamically from fields(), so a new
specialty only needs one new class + one row in the specialties table.
"""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from .exceptions import ValidationError


@dataclass(frozen=True)
class FormField:
    name: str
    label: str
    kind: str = "text"          # text | multiline | number | choice
    required: bool = True
    choices: tuple[str, ...] = field(default_factory=tuple)
    minimum: float | None = None
    maximum: float | None = None


class SpecialtyForm(ABC):
    key: str = ""
    title: str = ""

    @abstractmethod
    def fields(self) -> list[FormField]:
        """The fields of this specialty's clinical sheet."""

    def validate(self, data: dict) -> dict:
        """Return cleaned data or raise ValidationError."""
        cleaned: dict = {}
        known = {f.name for f in self.fields()}
        unknown = set(data) - known
        if unknown:
            raise ValidationError(f"Unknown field(s) for {self.title}: {', '.join(sorted(unknown))}")
        for f in self.fields():
            raw = data.get(f.name, "")
            text = str(raw).strip() if raw is not None else ""
            if not text:
                if f.required:
                    raise ValidationError(f"{f.label} is required.")
                cleaned[f.name] = ""
                continue
            if f.kind == "number":
                try:
                    num = float(text)
                except ValueError:
                    raise ValidationError(f"{f.label} must be a number.") from None
                if f.minimum is not None and num < f.minimum or f.maximum is not None and num > f.maximum:
                    raise ValidationError(f"{f.label} must be between {f.minimum} and {f.maximum}.")
                cleaned[f.name] = num
            elif f.kind == "choice":
                if text not in f.choices:
                    raise ValidationError(f"{f.label} must be one of: {', '.join(f.choices)}.")
                cleaned[f.name] = text
            else:
                if len(text) > 2000:
                    raise ValidationError(f"{f.label} is too long.")
                cleaned[f.name] = text
        self.extra_validation(cleaned)
        return cleaned

    def extra_validation(self, cleaned: dict) -> None:
        """Hook for rules that involve more than one field."""


class DentalForm(SpecialtyForm):
    key = "DENTAL"
    title = "Dental clinical record"

    def fields(self):
        return [
            FormField("affected_teeth", "Affected teeth (FDI numbers, e.g. 16, 17)"),
            FormField("treatment_type", "Treatment type", "choice",
                      choices=("Examination", "Restoration", "Extraction", "Root canal",
                               "Cleaning", "Orthodontics", "Other")),
            FormField("anesthesia", "Anesthesia used", "choice", choices=("Yes", "No")),
            FormField("dental_notes", "Dental chart notes", "multiline", required=False),
        ]

    def extra_validation(self, cleaned):
        teeth = [t.strip() for t in re.split(r"[,;\s]+", cleaned["affected_teeth"]) if t.strip()]
        for t in teeth:
            if not re.fullmatch(r"[1-4][1-8]|[5-8][1-5]", t):
                raise ValidationError(f"'{t}' is not a valid FDI tooth number.")
        cleaned["affected_teeth"] = ", ".join(teeth)


class PodiatryForm(SpecialtyForm):
    key = "PODIATRY"
    title = "Podiatry clinical record"

    def fields(self):
        return [
            FormField("affected_area", "Affected area", "choice",
                      choices=("Left foot", "Right foot", "Both feet")),
            FormField("treatment_type", "Treatment type", "choice",
                      choices=("Assessment", "Physical therapy", "Orthotics", "Nail care",
                               "Wound care", "Other")),
            FormField("pain_level", "Pain level (0-10)", "number", minimum=0, maximum=10),
            FormField("gait_notes", "Gait / mobility notes", "multiline", required=False),
            FormField("skin_nail_notes", "Skin and nail notes", "multiline", required=False),
        ]


class GeneralForm(SpecialtyForm):
    key = "GENERAL"
    title = "General specialist record"

    def fields(self):
        return [
            FormField("assessment", "Assessment", "multiline"),
            FormField("plan_notes", "Plan notes", "multiline", required=False),
        ]


FORMS: dict[str, SpecialtyForm] = {f.key: f for f in (DentalForm(), PodiatryForm(), GeneralForm())}


def get_form(template_key: str) -> SpecialtyForm:
    try:
        return FORMS[template_key]
    except KeyError:
        raise ValidationError(f"No clinical form template named '{template_key}'.") from None
