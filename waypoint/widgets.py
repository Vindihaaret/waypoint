"""Små byggeklosser som brukes flere steder i vinduet og dialogene. Stilene (wp-*) står i style.css."""

from __future__ import annotations

from gi.repository import Adw, Gtk, Pango

from .i18n import _


def toast(text: str, timeout: int = 5, **kw) -> Adw.Toast:
    """Alle korte meldinger lages her. Teksten er aldri markup: en feilmelding med «<» eller «&» ga ellers en helt tom
    melding."""
    return Adw.Toast(title=text, use_markup=False, timeout=timeout, **kw)


def set_class(widget: Gtk.Widget, name: str, on: bool):
    if on:
        widget.add_css_class(name)
    else:
        widget.remove_css_class(name)


def label(text="", css=(), xalign=0.0, wrap=False, **kw) -> Gtk.Label:
    lbl = Gtk.Label(label=text, xalign=xalign, wrap=wrap, **kw)
    if wrap:
        lbl.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    for c in css:
        lbl.add_css_class(c)
    return lbl


def page(title: str, content: Gtk.Widget, bottom: Gtk.Widget | None = None, tag: str | None = None,
         header_end: Gtk.Widget | None = None) -> Adw.NavigationPage:
    tv = Adw.ToolbarView()
    hb = Adw.HeaderBar()
    if header_end:
        hb.pack_end(header_end)
    tv.add_top_bar(hb)
    tv.set_content(content)
    if bottom:
        tv.add_bottom_bar(bottom)
    p = Adw.NavigationPage(title=title, child=tv)
    if tag:
        p.set_tag(tag)
    return p


def scrolled(child: Gtk.Widget, width: int = 720) -> Gtk.ScrolledWindow:
    clamp = Adw.Clamp(maximum_size=width, tightening_threshold=width - 120, child=child)
    sw = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
    sw.set_child(clamp)
    return sw


def vbox(spacing=12, margin=0) -> Gtk.Box:
    b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
    for side in ("top", "bottom", "start", "end"):
        getattr(b, f"set_margin_{side}")(margin)
    return b


def pill(text: str, suggested=True) -> Gtk.Button:
    b = Gtk.Button(label=text)
    b.add_css_class("pill")
    if suggested:
        b.add_css_class("suggested-action")
    return b


def bottom_bar(summary: Gtk.Widget, button: Gtk.Button) -> Gtk.Widget:
    bar = Gtk.Box(spacing=12)
    bar.add_css_class("wp-bottom-bar")
    summary.set_hexpand(True)
    bar.append(summary)
    bar.append(button)
    return bar


class ProgressView:
    """Siden med fremdrift for én kopi: ikon, tittel, fremdriftslinje, det som behandles nå, og én knapp. Brukes både
    av eksporten og av oppgavene; den som lager den, oppdaterer den med update() og eventuelt finish()."""

    def __init__(self, title: str, description: str, button: str, on_button, text: str = ""):
        self.status = Adw.StatusPage(icon_name="document-save-symbolic", title=title, description=description)
        self.bar = Gtk.ProgressBar(show_text=True)
        self.text = label(text, ("dim-label", "caption"), xalign=0.5, ellipsize=Pango.EllipsizeMode.MIDDLE)
        self.button = pill(button, suggested=False)
        self.button.set_halign(Gtk.Align.CENTER)
        self.button.set_margin_top(12)
        self.button.connect("clicked", lambda *_a: on_button())
        box = vbox(12)
        for w in (self.bar, self.text, self.button):
            box.append(w)
        self.status.set_child(Adw.Clamp(maximum_size=460, child=box))
        self.page = page(_("Sikkerhetskopi"), self.status)

    def update(self, fraction: float, text: str):
        self.bar.set_fraction(fraction)
        self.text.set_label(text)

    def finish(self, ok: bool, title: str, text: str):
        """Viser resultatet på samme side."""
        self.bar.set_visible(False)
        self.status.set_icon_name("object-select-symbolic" if ok else "dialog-warning-symbolic")
        if ok:
            self.status.add_css_class("wp-success")
        self.status.set_title(title)
        self.status.set_description(None)   # «kopien fortsetter i bakgrunnen» gjelder ikke lenger
        self.text.set_label(text)
        self.button.add_css_class("suggested-action")
