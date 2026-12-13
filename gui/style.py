"""Application-wide look and feel (Qt style sheet). Colours are defined once here."""
from __future__ import annotations

NAVY = "#1F3A5F"
BLUE = "#1F5FA8"
BG = "#F4F6FA"
BORDER = "#D5DBE5"
MUTED = "#6B7A90"

QSS = f"""
* {{ font-family: "Segoe UI", "Helvetica Neue", Arial, sans-serif; font-size: 10pt; color: #22304A; }}
QMainWindow, QDialog, QWidget#central {{ background: {BG}; }}

/* ---- header bar ---- */
QFrame#header {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {NAVY}, stop:1 #2F6DB0); }}
QLabel#appTitle {{ color: white; font-size: 16pt; font-weight: bold; background: transparent; }}
QLabel#appSubtitle {{ color: #C9D8EE; font-size: 9pt; background: transparent; }}
QLabel#userChip {{ color: white; background: rgba(255,255,255,45); border-radius: 13px; padding: 5px 14px; font-weight: bold; }}
QFrame#header QPushButton {{ color: white; background: rgba(255,255,255,30); border: 1px solid rgba(255,255,255,120); }}
QFrame#header QPushButton:hover {{ background: rgba(255,255,255,70); }}

/* ---- tabs ---- */
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 8px; background: white; top: -1px; }}
QTabBar::tab {{ background: #E4E9F1; padding: 9px 20px; margin-right: 3px; border-top-left-radius: 8px;
               border-top-right-radius: 8px; color: #33415C; }}
QTabBar::tab:selected {{ background: white; color: {NAVY}; font-weight: bold; }}
QTabBar::tab:hover:!selected {{ background: #D5DEEB; }}

/* ---- text ---- */
QLabel#pageTitle {{ font-size: 15pt; font-weight: bold; color: {NAVY}; }}
QLabel#hint {{ color: {MUTED}; }}
QLabel#sectionTitle {{ font-weight: bold; color: {NAVY}; font-size: 11pt; }}

/* ---- groups ---- */
QGroupBox {{ border: 1px solid {BORDER}; border-radius: 10px; margin-top: 14px; padding: 12px 10px 8px 10px;
            background: #FBFCFE; font-weight: bold; color: {NAVY}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 14px; padding: 0 6px; background: #FBFCFE; }}

/* ---- buttons ---- */
QPushButton {{ background: white; border: 1px solid #B8C2D3; border-radius: 7px; padding: 7px 14px; color: {NAVY}; }}
QPushButton:hover {{ background: #EAF0F8; border-color: {BLUE}; }}
QPushButton:pressed {{ background: #D9E4F3; }}
QPushButton:disabled {{ color: #9AA5B8; background: #F0F2F6; border-color: #DDE2EA; }}
QPushButton[kind="primary"] {{ background: {BLUE}; color: white; border: 1px solid {BLUE}; font-weight: bold; }}
QPushButton[kind="primary"]:hover {{ background: #2A74C6; }}
QPushButton[kind="primary"]:disabled {{ background: #A9BCD6; border-color: #A9BCD6; color: white; }}
QPushButton[kind="danger"] {{ color: #B3261E; border-color: #E3A9A5; }}
QPushButton[kind="danger"]:hover {{ background: #FDECEA; border-color: #B3261E; }}

/* ---- inputs ---- */
QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QDateTimeEdit {{
    border: 1px solid #C5CEDD; border-radius: 7px; padding: 6px 8px; background: white;
    selection-background-color: {BLUE}; selection-color: white; }}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDateTimeEdit:focus {{ border: 1px solid {BLUE}; }}
QTextBrowser {{ border: none; background: transparent; }}

/* ---- tables ---- */
QTableWidget {{ background: white; alternate-background-color: #F5F8FC; border: 1px solid {BORDER}; border-radius: 8px;
               gridline-color: #E6EAF1; selection-background-color: #CFE0F5; selection-color: #10233F; }}
QTableWidget::item {{ padding: 4px; }}
QHeaderView::section {{ background: {NAVY}; color: white; padding: 8px 6px; border: none;
                       border-right: 1px solid #2F5D8C; font-weight: bold; }}
QScrollBar:vertical {{ width: 12px; background: transparent; }}
QScrollBar::handle:vertical {{ background: #C5CEDD; border-radius: 6px; min-height: 30px; }}

/* ---- status banners ---- */
QLabel#lockBanner {{ border-radius: 9px; padding: 10px 14px; font-weight: bold; }}
QLabel#lockBanner[state="free"] {{ background: #EEF1F6; color: #44546A; border: 1px solid #D3DAE6; }}
QLabel#lockBanner[state="mine"] {{ background: #E3F5E8; color: #1B6B34; border: 1px solid #9AD3AC; }}
QLabel#lockBanner[state="locked"] {{ background: #FFF1D6; color: #8A5A00; border: 1px solid #F0CE85; }}
QLabel#warnBanner {{ background: #FDE8E8; color: #B3261E; border: 1px solid #F0B4B0; border-radius: 9px;
                    padding: 9px 14px; font-weight: bold; }}

/* ---- KPI cards (finance) ---- */
QFrame#card {{ background: white; border: 1px solid {BORDER}; border-radius: 12px; }}
QLabel#cardTitle {{ color: {MUTED}; font-size: 8.5pt; }}
QLabel#cardValue {{ color: {NAVY}; font-size: 15pt; font-weight: bold; }}
QLabel#cardValueBad {{ color: #B3261E; font-size: 15pt; font-weight: bold; }}

QStatusBar {{ background: #E4E9F1; color: #33415C; }}
QToolTip {{ background: {NAVY}; color: white; border: none; padding: 5px; }}
"""


def apply_style(app) -> None:
    """Fusion + our style sheet: looks the same on Windows, macOS and Linux."""
    app.setStyle("Fusion")
    app.setStyleSheet(QSS)
