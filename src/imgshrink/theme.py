"""Colours and widget styling for light and dark mode."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication

HERE = Path(__file__).parent

LIGHT = dict(bg="#F3F5F8", surface="#FFFFFF", line="#D9DEE6", text="#171C24", muted="#586373",
             accent="#2356B8", accent_hover="#1A4494", on_accent="#FFFFFF", track="#DDE2EA",
             soft="#E5EDFB", error="#B3261E")
DARK = dict(bg="#13161B", surface="#1C2027", line="#333A45", text="#E8ECF2", muted="#9CA7B6",
            accent="#8AB4FF", accent_hover="#A9C8FF", on_accent="#0B1B38", track="#333A45",
            soft="#22314D", error="#FF9A8F")


def theme() -> dict:
    dark = QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    return DARK if dark else LIGHT


def size_text(n: float) -> str:
    if n < 1_000_000:
        return f"{max(1, round(n / 1000))} KB"
    return f"{n / 1_000_000:.1f} MB" if n < 1_000_000_000 else f"{n / 1_000_000_000:.2f} GB"


def change_text(before: int, after: int) -> str:
    percent = 100 * (after / before - 1) if before else 0
    if percent <= -99:
        return f"−{int(-percent * 10) / 10}%"  # never round up to "100%"
    return f"−{-percent:.0f}%" if round(percent) < 0 else f"+{percent:.0f}%"


def stylesheet(c: dict) -> str:
    kind = "dark" if c is DARK else "light"
    tick = (HERE / f"tick-{kind}.png").as_posix()
    arrow = (HERE / f"arrow-{kind}.png").as_posix()
    return f"""
    QWidget {{ color: {c['text']}; font-size: 13px; }}
    QMainWindow, #page, #compare {{ background: {c['bg']}; }}
    QLabel, QCheckBox, QRadioButton {{ background: transparent; }}
    #panel {{ background: {c['surface']}; border-top: 1px solid {c['line']}; }}
    #drop {{ background: {c['surface']}; border: 2px dashed {c['line']}; border-radius: 12px; }}
    #drop[active="true"] {{ border-color: {c['accent']}; background: {c['soft']}; }}
    #dropTitle {{ font-size: 22px; font-weight: 600; }}
    #muted {{ color: {c['muted']}; }}
    #total {{ font-weight: 600; }}
    QListView {{ background: {c['surface']}; border: none; border-top: 1px solid {c['line']}; outline: 0; }}
    #level {{ background: {c['bg']}; border: 1px solid {c['line']}; border-radius: 8px; }}
    #level[on="true"] {{ background: {c['soft']}; border-color: {c['accent']}; }}
    #level[focus="true"] {{ border: 2px solid {c['accent']}; }}
    QRadioButton {{ font-weight: 600; }}
    QRadioButton, QCheckBox {{ spacing: 8px; }}
    QRadioButton::indicator {{ width: 14px; height: 14px; border-radius: 8px;
                               border: 1px solid {c['muted']}; background: {c['surface']}; }}
    QRadioButton::indicator:checked {{ width: 6px; height: 6px; border: 5px solid {c['accent']}; }}
    QCheckBox::indicator {{ width: 14px; height: 14px; border-radius: 4px;
                            border: 1px solid {c['muted']}; background: {c['surface']}; }}
    QCheckBox::indicator:checked {{ border-color: {c['accent']}; background: {c['accent']};
                                    image: url("{tick}"); }}
    QCheckBox::indicator:focus {{ border: 2px solid {c['accent']}; }}
    QPushButton {{ background: {c['surface']}; border: 1px solid {c['line']}; border-radius: 6px;
                   padding: 6px 12px; }}
    QPushButton:hover, QPushButton:focus {{ border-color: {c['accent']}; }}
    QPushButton:checked {{ background: {c['soft']}; border-color: {c['accent']}; }}
    QPushButton:disabled {{ color: {c['muted']}; background: {c['track']}; border-color: {c['track']}; }}
    QPushButton#primary {{ background: {c['accent']}; color: {c['on_accent']}; font-weight: 600;
                           border-color: {c['accent']}; padding: 9px 20px; }}
    QPushButton#primary:hover {{ background: {c['accent_hover']}; }}
    QPushButton#primary:focus {{ border: 2px solid {c['text']}; }}
    QPushButton#primary:disabled {{ background: {c['track']}; color: {c['muted']};
                                    border-color: {c['track']}; }}
    QPushButton#quiet {{ background: transparent; border-color: transparent; color: {c['text']}; }}
    QPushButton#quiet:hover, QPushButton#quiet:focus {{ border-color: {c['line']}; }}
    QPushButton#quiet:disabled {{ color: {c['muted']}; }}
    QSpinBox, QComboBox {{ background: {c['surface']}; border: 1px solid {c['line']};
                      border-radius: 5px; padding: 4px 8px; selection-background-color: {c['accent']}; }}
    QSpinBox:focus, QComboBox:focus {{ border-color: {c['accent']}; }}
    QSpinBox:disabled, QComboBox:disabled {{ color: {c['muted']}; }}
    QComboBox::drop-down {{ border: none; width: 22px; }}
    QComboBox::down-arrow {{ image: url("{arrow}"); width: 12px; height: 12px; }}
    QComboBox QAbstractItemView {{ background: {c['surface']}; border: 1px solid {c['line']};
                      selection-background-color: {c['soft']}; selection-color: {c['text']}; outline: 0; }}
    QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px; }}
    QScrollBar::handle:vertical {{ background: {c['line']}; border-radius: 4px; min-height: 30px; }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page
        {{ background: none; height: 0; }}
    """
