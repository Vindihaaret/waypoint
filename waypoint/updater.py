"""Se etter, hent og installer nye versjoner av Waypoint fra GitHub.

Sjekken bruker GitHubs offentlige API uten innlogging, og ingen data om brukeren sendes. Waypoint er installert
i hjemmemappen (~/.local/share/waypoint/app), så install.sh fra den nedlastede versjonen kjøres uten
administratorpassord. Oppdatering fra appen gjelder bare en installert Waypoint, ikke en kopi av kildekoden.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import signal
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from . import __version__, settings

REPO = "Vindihaaret/waypoint"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
TARBALL = f"https://github.com/{REPO}/archive/refs/tags/{{tag}}.tar.gz"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"
UPDATE_INTERVALS = {"daily": 24 * 3600, "weekly": 7 * 24 * 3600, "monthly": 30 * 24 * 3600, "never": None}
STARTUP_GAP = 10 * 60   # vinduet og statusfeltikonet starter ofte samtidig: én sjekk holder
RETRY_AFTER = (120, 600, 1800)   # en automatisk sjekk som feilet (nettet er ofte ikke oppe ved innlogging)
INSTALL_RETRY = 6 * 3600   # en automatisk installasjon som feilet, prøves ikke igjen før
REMIND_DAYS = {"daily": 1, "weekly": 7, "monthly": 30, "never": 7}   # minne om samme versjon igjen etter


class UpdateError(Exception):
    pass


def parse_version(v: str | None):
    """«v1.2.3» / «1.2» → (1, 2, 3). Ugyldig → None."""
    m = re.fullmatch(r"v?(\d+)(?:\.(\d+))?(?:\.(\d+))?", (v or "").strip())
    return tuple(int(x or 0) for x in m.groups()) if m else None


def is_newer(tag: str, current: str = __version__) -> bool:
    new, cur = parse_version(tag), parse_version(current)
    return bool(new and cur and new > cur)


def install_dir() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "waypoint" / "app"


def is_installed() -> bool:
    """True når denne koden kjører fra installasjonen i hjemmemappen (ikke fra en kildekodemappe)."""
    here = Path(__file__).resolve().parent
    return str(here).startswith(str(install_dir().resolve()) + os.sep)


def current_version() -> str:
    """Versjonen som er installert nå. En prosess som har kjørt siden før en oppdatering, har en eldre __version__
    og ville ellers funnet (og installert) den samme versjonen om igjen."""
    if is_installed():
        try:
            m = re.search(r'__version__\s*=\s*"([^"]+)"',
                          (install_dir() / "waypoint" / "__init__.py").read_text(encoding="utf-8"))
            if m and parse_version(m.group(1)):
                return m.group(1)
        except (OSError, ValueError):
            pass
    return __version__


def fetch_latest(timeout: int = 15) -> dict | None:
    """Siste utgivelse som {"tag", "version", "name", "notes", "url"}, eller None hvis det ikke finnes noen ennå."""
    req = urllib.request.Request(API_LATEST, headers={"Accept": "application/vnd.github+json",
                                                      "User-Agent": f"waypoint/{__version__}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as e:
        if e.code == 404:  # ingen utgivelser publisert ennå
            return None
        raise UpdateError(str(e)) from e
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise UpdateError(str(e) or type(e).__name__) from e
    if not isinstance(data, dict) or not isinstance(data.get("tag_name") or "", str):
        raise UpdateError("unexpected answer from GitHub")
    tag = data.get("tag_name") or ""
    if not parse_version(tag) or data.get("draft") or data.get("prerelease"):
        return None
    return {"tag": tag, "version": ".".join(map(str, parse_version(tag))), "name": data.get("name") or tag,
            "notes": (data.get("body") or "").strip(), "url": data.get("html_url") or RELEASES_PAGE}


def download(tag: str, timeout: int = 120) -> tuple[Path, Path]:
    """Laster ned og pakker ut kildekoden for en utgivelse. Returnerer (midlertidig mappe, mappe med install.sh)."""
    if not parse_version(tag):
        raise UpdateError(f"invalid tag: {tag!r}")
    base = Path(tempfile.mkdtemp(prefix="waypoint-update-"))
    archive = base / "source.tar.gz"
    req = urllib.request.Request(TARBALL.format(tag=tag), headers={"User-Agent": f"waypoint/{__version__}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp, open(archive, "wb") as f:
            shutil.copyfileobj(resp, f)
        return base, extract(archive, base / "src", tag)
    except BaseException:
        shutil.rmtree(base, ignore_errors=True)
        raise


def extract(archive: Path, target: Path, tag: str) -> Path:
    """Trygg utpakking (bare vanlige filer og mapper, ingen stier utenfor målmappen) og kontroll av at innholdet
    faktisk er Waypoint i riktig versjon."""
    target.mkdir(parents=True, exist_ok=True)
    real = os.path.realpath(target)
    with tarfile.open(archive, "r:gz") as tar:
        members = tar.getmembers()
        for m in members:
            path = os.path.realpath(os.path.join(target, m.name))
            if not path.startswith(real + os.sep):
                raise UpdateError(f"unsafe path in archive: {m.name}")
            if not (m.isfile() or m.isdir()):
                raise UpdateError(f"unexpected entry in archive: {m.name}")
        tar.extractall(target, members=members, filter="data")
    roots = [d for d in target.iterdir() if d.is_dir()]
    if len(roots) != 1:
        raise UpdateError("unexpected archive layout")
    src = roots[0]
    init = src / "waypoint" / "__init__.py"
    if not ((src / "install.sh").is_file() and init.is_file()):
        raise UpdateError("the download does not look like Waypoint")
    m = re.search(r'__version__\s*=\s*"([^"]+)"', init.read_text(encoding="utf-8"))
    if not m or parse_version(m.group(1)) != parse_version(tag):
        raise UpdateError(f"version mismatch in download ({m.group(1) if m else '?'} vs {tag})")
    return src


class Busy(UpdateError):
    """En sikkerhetskopi eller kontroll pågår; oppdateringen må vente."""


def busy() -> bool:
    """True når en sikkerhetskopi kjører (i en hvilken som helst prosess) eller noen holder låsen for kopiene.
    Da skal ikke koden i ~/.local/share/waypoint/app byttes ut: kopien henter moduler underveis og kunne fått en
    blanding av gammel og ny kode."""
    if settings.running_jobs():
        return True
    from . import auto
    lock = auto._Lock()
    try:
        return not lock.acquire()
    finally:
        lock.close()  # slipper låsen igjen med en gang


def install(tag: str, log=print) -> None:
    """Henter utgivelsen og kjører install.sh fra den (uten root, siden Waypoint ligger i hjemmemappen).
    Holder låsen for sikkerhetskopiene mens den kjører, så ingen kopi kan starte midt i oppdateringen."""
    if not is_installed():
        raise UpdateError("not an installed Waypoint")
    from . import auto
    from .i18n import _
    lock = auto._Lock()
    if settings.running_jobs() or not lock.acquire():
        lock.close()
        raise Busy(_("En sikkerhetskopi pågår – prøv igjen når den er ferdig"))
    try:
        _install(tag, log)
    finally:
        lock.close()


def _install(tag: str, log) -> None:
    base, src = download(tag)
    try:
        # Uten terminal og med WAYPOINT_SKIP_DEPS: install.sh skal ikke prøve å installere pakker med sudo her.
        p = subprocess.run(["bash", str(src / "install.sh")], cwd=src, capture_output=True, text=True, timeout=300,
                           stdin=subprocess.DEVNULL, env={**os.environ, "WAYPOINT_SKIP_DEPS": "1"})
        from . import debuglog
        debuglog.command(["install.sh", tag], p.returncode, p.stdout, p.stderr)
        for line in (p.stdout + p.stderr).splitlines():
            log(line)
        if p.returncode != 0:
            raise UpdateError((p.stderr or p.stdout).strip().splitlines()[-1] if (p.stderr or p.stdout).strip()
                              else f"install.sh exited with code {p.returncode}")
    finally:
        shutil.rmtree(base, ignore_errors=True)


def restart_tray():
    """Starter statusfeltikonet på nytt, så det bruker den nye versjonen. Et ikon som kjører, bytter ut seg selv
    (SIGUSR1, tray.main) – også når det er ikonet som kaller denne. Startet vi det herfra i stedet, ville systemd
    stoppet det sammen med tjenesten når det er timeren som oppdaterer. Eldre ikoner avslutter på SIGUSR1."""
    from . import tray
    signalled = []
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            args = (proc / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if len(args) >= 4 and args[0].endswith(b"python3") and args[1:4] == [b"-m", b"waypoint", b"tray"]:
            try:
                os.kill(int(proc.name), signal.SIGUSR1)
                signalled.append(proc)
            except OSError:
                pass
    time.sleep(1)
    deadline = time.time() + 10
    while time.time() < deadline and any(p.exists() for p in signalled) and not tray.is_running():
        time.sleep(0.2)   # samme prosess, i ferd med å starte den nye versjonen
    tray.start()


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _ago(iso: str | None) -> float:
    try:
        return time.time() - datetime.fromisoformat(iso or "").timestamp()
    except ValueError:
        return 1e12


def check(log=print) -> dict | None:
    """Ser etter en ny versjon nå. Lagrer resultatet i status og returnerer utgivelsen hvis den er nyere. En sjekk
    som lykkes, nullstiller nye forsøk etter feil."""
    info = fetch_latest()
    newer = info if info and is_newer(info["tag"], current_version()) else None
    settings.update_status(update_checked=_now(), update_available=newer["tag"] if newer else None,
                           update_error=None, update_failures=0, update_failed=None)
    return newer


def _last_attempt(status: dict) -> float:
    """Sekunder siden forrige forsøk, vellykket eller ikke."""
    return min(_ago(status.get("update_checked")), _ago(status.get("update_failed")))


def due(cfg: dict, status: dict, startup: bool = False) -> bool:
    """Er det tid for å se etter en ny versjon? Etter en feilet automatisk sjekk: nytt forsøk etter RETRY_AFTER.
    Ved oppstart (hvis brukeren vil det) når forrige forsøk er mer enn STARTUP_GAP siden, ellers etter intervallet."""
    if not cfg.get("update_check", True):
        return False
    failures = int(status.get("update_failures") or 0)
    if 0 < failures <= len(RETRY_AFTER) and _ago(status.get("update_failed")) >= RETRY_AFTER[failures - 1]:
        return True
    ago = _last_attempt(status)
    if startup and cfg.get("update_on_start", True):
        return ago >= STARTUP_GAP
    interval = UPDATE_INTERVALS.get(cfg.get("update_interval"), UPDATE_INTERVALS["daily"])
    return interval is not None and ago >= interval


def should_remind(tag: str, notified, now: float, days: float) -> bool:
    """Skal brukeren varsles om versjonen tag? Ja hvis det er en annen versjon enn sist, eller det er minst days
    dager siden sist (eller tidspunktet mangler)."""
    if not isinstance(notified, dict) or notified.get("tag") != tag:
        return True
    at = notified.get("at")
    if not isinstance(at, (int, float)) or isinstance(at, bool):
        return True
    return now - at >= days * 86400


def mark_notified(tag: str):
    """Husk at brukeren har sett versjonen tag nå (varsel, eller «klar til å installeres» i Innstillinger)."""
    settings.update_status(update_notified={"tag": tag, "at": time.time()})


def pending(cfg: dict, status: dict) -> str | None:
    """En versjon som alt er funnet (f.eks. av vinduet, som ikke installerer selv) og som skal installeres
    automatisk nå, uansett når neste sjekk er. Etter et mislykket forsøk ventes det INSTALL_RETRY."""
    tag = status.get("update_available")
    if not (tag and cfg.get("update_check", True) and cfg.get("update_auto") and is_installed()):
        return None
    if not is_newer(tag, current_version()):
        return None
    tried = status.get("update_install_tried")
    if isinstance(tried, dict) and tried.get("tag") == tag and _ago(tried.get("at")) < INSTALL_RETRY:
        return None
    return tag


def wanted(cfg: dict, status: dict, startup: bool = False) -> bool:
    """Har maybe_update noe å gjøre nå?"""
    return due(cfg, status, startup) or pending(cfg, status) is not None


def background_installer(cfg: dict) -> bool:
    """Finnes det noe annet enn vinduet som kan installere oppdateringer (statusfeltikonet eller timeren)?"""
    return bool(cfg.get("tray", True)) or any(j.get("enabled") for j in settings.jobs())


def _auto_install(tag: str, log) -> bool:
    """Installerer automatisk og sier fra. Kaster Busy når en kopi kjører."""
    from . import auto
    from .i18n import _
    # Lagres før forsøket: da gjentas det ikke hvert minutt, heller ikke om prosessen stopper midt i det.
    settings.update_status(update_install_tried={"tag": tag, "at": _now()})
    try:
        install(tag, log)
    except Busy:
        settings.update_status(update_install_tried=None)   # ikke et forsøk: prøv igjen når kopien er ferdig
        raise
    except Exception as e:  # noqa: BLE001 – også avbrutt nedlasting (HTTPException) og ødelagt arkiv (TarError)
        settings.update_status(update_error=str(e))
        auto.notify_once("update-failed:" + tag, _("Oppdateringen av Waypoint feilet"), str(e))
        return False
    settings.update_status(update_available=None, update_installed=tag, update_install_tried=None)
    auto.notify(_("Waypoint er oppdatert"), _("Ny versjon: {}").format(tag.lstrip("v")))
    restart_tray()
    return True


def maybe_update(log=print, force: bool = False, startup: bool = False, allow_install: bool = True) -> str | None:
    """Kjøres ved oppstart (startup=True) og jevnlig (timeren, statusfeltet). Ser etter nye versjoner når due()
    sier det, og installerer dem – eller en som alt er funnet (pending) – hvis brukeren har valgt det og
    allow_install er sann. Returnerer taggen som ble installert."""
    from . import debuglog
    log = debuglog.tee(log, "update: ")
    cfg = settings.load()
    st = settings.read_status()
    if not force and not due(cfg, st, startup):
        tag = pending(cfg, st) if allow_install else None
        try:
            return tag if tag and not busy() and _auto_install(tag, log) else None
        except Busy:
            return None
    try:
        newer = check(log)
    except Exception as e:  # noqa: BLE001 – en feil som ikke lagres, ville blitt prøvd igjen hvert minutt
        # Teller ikke som sjekket: prøv igjen etter RETRY_AFTER (høyst så mange ganger), ellers etter intervallet.
        # En sjekk ved oppstart eller etter intervallet begynner på nytt; bare nye forsøk teller videre.
        failures = int(st.get("update_failures") or 0)
        failures = failures + 1 if not startup and failures <= len(RETRY_AFTER) else 1
        settings.update_status(update_failed=_now(), update_failures=failures, update_error=str(e))
        if failures <= len(RETRY_AFTER):
            debuglog.debug("update check failed (%s), trying again in %s s", e, RETRY_AFTER[failures - 1])
        else:
            debuglog.debug("update check failed (%s), no more retries", e)
        return None
    if not newer:
        return None
    from . import auto
    from .i18n import _
    if allow_install and pending(cfg, settings.read_status()) and not busy():
        try:
            return newer["tag"] if _auto_install(newer["tag"], log) else None
        except Busy:
            pass  # en kopi startet akkurat nå: si fra om den nye versjonen i stedet (under)
    days = REMIND_DAYS.get(cfg.get("update_interval"), 1)
    if should_remind(newer["tag"], settings.read_status().get("update_notified"), time.time(), days):
        mark_notified(newer["tag"])
        auto.notify(_("Ny versjon av Waypoint"),
                    _("Versjon {} er klar. Oppdater fra Innstillinger → Generelt.").format(newer["version"]))
    return None
