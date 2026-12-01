"""Local ATS — launcher.

Double-click and it takes care of the setup:
  1. Offers to install Ollama if it is missing, and checks what it downloads
  2. Starts Ollama if not running
  3. Offers to download the most accurate model this PC runs well
  4. Starts the ATS server
  5. Opens the browser

Steps 1 and 3 fetch something from the internet and put it on the machine, so
each one says what it is about to do and waits to be told to go ahead. They
used to happen silently.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import webbrowser

# Used when the hardware cannot be read; normally the model is sized to the PC.
DEFAULT_MODEL = "qwen3:14b"
OLLAMA_INSTALLER_URL = "https://ollama.com/download/OllamaSetup.exe"

# Requests to the local Ollama must never go through a proxy set for the internet.
_LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _project_root() -> str:
    """Directory next to the .exe (frozen) or the source tree root."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def _read_dotenv_model() -> str | None:
    env_path = os.path.join(_project_root(), ".env")
    if not os.path.isfile(env_path):
        return None
    try:
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if s.startswith("LLM_MODEL="):
                    return s.split("=", 1)[1].strip().strip('"').strip("'") or None
    except OSError:
        pass
    return None


def _read_runtime_model() -> str | None:
    path = os.path.join(_project_root(), "data", "settings.json")
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.loads(f.read() or "{}")
        llm = data.get("llm", {}) if isinstance(data, dict) else {}
        return llm.get("model") if isinstance(llm, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _configured_model() -> str | None:
    """The model set in Settings, LLM_MODEL or .env, in that order of precedence."""
    for m in (_read_runtime_model(), os.environ.get("LLM_MODEL"), _read_dotenv_model()):
        if m and m.strip():
            return m.strip()
    return None


def resolve_default_model() -> str:
    return _configured_model() or DEFAULT_MODEL


def recommended_model() -> str:
    """The most accurate model that fits this machine's memory and disk."""
    try:
        from backend.core.hardware import default_model, detect_hardware

        return default_model(detect_hardware())
    except Exception:
        return DEFAULT_MODEL


def choose_model() -> tuple[str, str | None]:
    """Return the model to use and, when upgrading, the retired model it replaces."""
    from backend.core.hardware import RETIRED_MODELS

    configured = _configured_model()
    if configured and configured.lower() not in RETIRED_MODELS:
        return configured, None
    return recommended_model(), configured


def persist_runtime_model(model: str) -> None:
    data_dir = os.path.join(_project_root(), "data")
    os.makedirs(data_dir, exist_ok=True)
    path = os.path.join(data_dir, "settings.json")
    existing = {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            existing = json.loads(f.read() or "{}")
    except (OSError, json.JSONDecodeError):
        pass
    if not isinstance(existing, dict):
        existing = {}
    existing.setdefault("llm", {})
    existing["llm"]["model"] = model
    with open(path, "w", encoding="utf-8") as f:
        json.dump(existing, f, indent=2)
        f.write("\n")


def _title(text):
    try:
        import ctypes
        ctypes.windll.kernel32.SetConsoleTitleW(text)
    except Exception:
        pass


def _banner(msg):
    print(f"\n  >>> {msg}\n")


def _ollama_exe() -> str | None:
    found = shutil.which("ollama")
    if found:
        return found
    common = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe")
    if os.path.isfile(common):
        return common
    return None


def _ollama_reachable() -> bool:
    try:
        req = urllib.request.Request("http://localhost:11434/api/tags", method="GET")
        with _LOCAL.open(req, timeout=5) as resp:
            return resp.status == 200
    except Exception:
        return False


def _ask(question: str, *, default: bool = False) -> bool:
    """A yes/no question. Anything that is not a clear answer is a no.

    A launcher started by a script, or with no console attached, reads EOF
    here. Silence is not consent, so that answers no and the caller explains
    what to do by hand.
    """
    try:
        answer = input(f"\n  {question} {'[Y/n]' if default else '[y/N]'}: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    if not answer:
        return default
    return answer in {"y", "yes"}


def _download_bytes(url: str) -> int | None:
    """How large the download is, asked of the server before fetching it."""
    try:
        request = urllib.request.Request(url, method="HEAD")
        with urllib.request.urlopen(request, timeout=30) as response:
            return int(response.headers.get("Content-Length") or 0) or None
    except Exception:
        return None


def _signature_of(path: str) -> tuple[str, str]:
    """Windows' own verdict on a downloaded program, as (status, signer).

    ``Valid`` means the file carries a signature that chains to a certificate
    this machine trusts and has not been altered since it was signed. Anything
    else - unsigned, altered, expired, untrusted - is not ``Valid``. If the
    check itself cannot be run the status is ``NotChecked``, which is treated
    as a failure rather than a pass.
    """
    script = (
        "$ErrorActionPreference='Stop';"
        "$s = Get-AuthenticodeSignature -LiteralPath $env:ATS_INSTALLER_PATH;"
        "Write-Output $s.Status;"
        "Write-Output $s.SignerCertificate.Subject"
    )
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=120,
            env=dict(os.environ, ATS_INSTALLER_PATH=path),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as exc:
        return "NotChecked", str(exc)
    lines = [line.strip() for line in (result.stdout or "").splitlines() if line.strip()]
    if result.returncode != 0 or not lines:
        return "NotChecked", (result.stderr or "").strip()
    return lines[0], lines[1] if len(lines) > 1 else ""


def _install_ollama() -> bool:
    """Offer to install Ollama, and install it only if told to.

    This used to download an installer from the internet and run it silently:
    third-party software put on someone's computer without a word, from a file
    nothing had checked. Now the download is described before it happens, and
    what arrives has to carry a signature Windows trusts before it is run.
    """
    _title("Local ATS - Ollama is not installed")
    size = _download_bytes(OLLAMA_INSTALLER_URL)
    print()
    print("  Local ATS reads CVs with an AI model that runs on this computer.")
    print("  Hosting that model is Ollama's job - a free program from ollama.com,")
    print("  which is not installed yet.")
    print()
    print("  With your go-ahead, Local ATS will:")
    print(f"    1. download {OLLAMA_INSTALLER_URL}"
          f"{f'  (about {size / 1024 ** 3:.1f} GB)' if size else ''}")
    print("    2. check that Windows recognises the signature on it")
    print("    3. run it, which installs Ollama for this account")
    print()
    print("  Your CVs stay on this computer whatever you choose: the installer")
    print("  is the only thing fetched, and nothing is uploaded.")

    if not _ask("Install Ollama now?"):
        print("\n    Nothing was downloaded. Local ATS will still start, but it")
        print("    cannot read CVs until Ollama is installed.")
        print("    To install it yourself:  https://ollama.com/download")
        return False

    # A directory of its own, so nothing can swap the file between the
    # download finishing and it being run.
    folder = tempfile.mkdtemp(prefix="localats-ollama-")
    installer = os.path.join(folder, "OllamaSetup.exe")
    try:
        print("\n    Downloading from ollama.com ...")
        urllib.request.urlretrieve(OLLAMA_INSTALLER_URL, installer)
        print(f"    Downloaded {os.path.getsize(installer) / 1024 ** 2:,.0f} MB."
              f" Checking the signature ...")

        status, signer = _signature_of(installer)
        if status != "Valid":
            print(f"\n  STOPPED: Windows will not vouch for that download ({status}).")
            print("  It has been deleted without being run. Download Ollama yourself")
            print("  from https://ollama.com/download if this keeps happening.")
            return False

        print(f"    Signed by: {signer or 'an unnamed publisher'}")
        if "ollama" not in signer.lower():
            print("    That is not the publisher this download is expected to carry.")
            if not _ask("Run it anyway?"):
                print("\n    Left alone. Nothing was installed.")
                return False

        print("    Installing (this may take a minute) ...")
        subprocess.run([installer, "/VERYSILENT", "/NORESTART"], check=True, timeout=600)
        print("    Ollama installed.")
        return True
    except Exception as exc:
        print(f"\n  ERROR: Could not install Ollama: {exc}")
        print("  Install it from https://ollama.com/download, then start Local ATS again.")
        return False
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _start_ollama():
    _banner("Starting Ollama...")

    exe = _ollama_exe()
    if not exe:
        local_app = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama")
        for name in ("ollama app.exe", "ollama.exe"):
            candidate = os.path.join(local_app, name)
            if os.path.isfile(candidate):
                exe = candidate
                break

    if not exe:
        print("    WARNING: Cannot find ollama executable.")
        return

    # Try 'ollama serve' first, fall back to the desktop app exe
    try:
        subprocess.Popen(
            [exe, "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        app_exe = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama app.exe")
        if os.path.isfile(app_exe):
            try:
                os.startfile(app_exe)
            except Exception:
                pass

    for i in range(40):
        if _ollama_reachable():
            print("    Ollama is running.")
            return
        time.sleep(1)
        if i % 5 == 4:
            print(f"    Waiting for Ollama... ({i + 1}s)")

    print("    WARNING: Ollama may not have started. AI features may not work.")


def _get_installed_models() -> list:
    try:
        req = urllib.request.Request("http://localhost:11434/api/tags", method="GET")
        with _LOCAL.open(req, timeout=10) as resp:
            data = json.loads(resp.read())
            return [m.get("name", "") for m in data.get("models", [])]
    except Exception:
        return []


def _model_matches(want: str, have: str) -> bool:
    want = (want or "").strip().lower()
    have = (have or "").strip().lower()
    if not want or not have:
        return False
    if want == have:
        return True
    if ":" not in want and have.startswith(f"{want}:"):
        return True
    if ":" not in have and want.startswith(f"{have}:"):
        return True
    return False


def _download_size_gb(model: str) -> float | None:
    """Approximate download size of a catalogued model."""
    try:
        from backend.core.hardware import MODEL_CATALOGUE
    except Exception:
        return None
    for entry in MODEL_CATALOGUE:
        if _model_matches(entry["id"], model):
            return float(entry["weights_gb"])
    return None


def _ollama_free_disk_gb() -> float | None:
    """Free space on the drive Ollama keeps its models on."""
    path = os.environ.get("OLLAMA_MODELS") or os.path.join(os.path.expanduser("~"), ".ollama")
    while not os.path.exists(path) and os.path.dirname(path) != path:
        path = os.path.dirname(path)
    try:
        return shutil.disk_usage(path).free / (1024 ** 3)
    except OSError:
        return None


def _has_room_for(model: str) -> bool:
    size, free = _download_size_gb(model), _ollama_free_disk_gb()
    if size is None or free is None or free >= size + 1.0:
        return True
    print(f"    Not enough disk space to download '{model}': it needs about {size + 1.0:.1f} GB")
    print(f"    and {free:.1f} GB is free on the drive Ollama uses. Free some space and restart.")
    return False


def _smaller_models(model: str) -> list[str]:
    """Catalogued models less accurate than ``model``, best first."""
    try:
        from backend.core.hardware import MODEL_CATALOGUE
    except Exception:
        return []
    ids = [entry["id"] for entry in MODEL_CATALOGUE]
    position = next((i for i, m in enumerate(ids) if _model_matches(m, model)), None)
    return ids[position + 1:] if position is not None else []


def _agree_to_download(model: str) -> bool:
    """A model is gigabytes over somebody's own connection, so ask first.

    Unlike the Ollama installer this is the thing the program is for, and the
    size is stated, so pressing Enter accepts it.
    """
    size = _download_size_gb(model)
    print()
    print(f"  The AI model '{model}' is not on this computer yet"
          f"{f' (about {size:g} GB)' if size else ''}.")
    print("  It comes from Ollama's model library, once, and then stays here.")
    if _ask("Download it now?", default=True):
        return True
    print("\n    Not downloaded. Local ATS will start, but it cannot read CVs")
    print("    until a model is installed - the Settings page can fetch one,")
    print(f"    or run:  ollama pull {model}")
    return False


def _pull_model(model: str):
    """Pull a model using the ollama CLI so the user sees download progress.

    There is no time limit: a large model on a slow connection can take hours,
    and a download that is stopped resumes where it left off next time.
    """
    size = _download_size_gb(model)
    _banner(f"Downloading AI model '{model}'{f' (about {size:g} GB)' if size else ''}, first time only...")
    print("    This can take a while depending on your internet speed.")
    print()

    exe = _ollama_exe()
    if exe:
        # Use CLI — shows a real progress bar in the console
        try:
            result = subprocess.run([exe, "pull", model])
            if result.returncode == 0:
                print(f"\n    Model '{model}' ready!")
                return
            print(f"\n    CLI pull exited with code {result.returncode}, trying API...")
        except Exception as exc:
            print(f"\n    CLI pull failed ({exc}), trying API...")

    # Fallback: use the HTTP API with streaming so we can show progress
    try:
        body = json.dumps({"model": model, "name": model, "stream": True}).encode()
        req = urllib.request.Request(
            "http://localhost:11434/api/pull",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        last_pct = -1
        # The timeout applies to each read, so it only fires if progress stops.
        with _LOCAL.open(req, timeout=600) as resp:
            for line in resp:
                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if chunk.get("error"):
                    raise RuntimeError(chunk["error"])
                status = chunk.get("status", "")
                total = chunk.get("total", 0)
                completed = chunk.get("completed", 0)
                if total > 0:
                    pct = int(completed * 100 / total)
                    if pct != last_pct and pct % 5 == 0:
                        print(f"    {status}  {pct}%")
                        last_pct = pct
                elif status:
                    print(f"    {status}")
        print(f"\n    Model '{model}' ready!")
    except Exception as exc:
        print(f"\n    WARNING: Could not pull model: {exc}")
        print(f"    Pull it manually:  ollama pull {model}")


def _is_local_ats(url: str, app_name: str) -> bool:
    """True when the server at ``url`` is this application, not some other program."""
    # Loopback requests must never be sent to a proxy configured for the internet.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"{url}/api", timeout=3) as resp:
            return json.loads(resp.read()).get("app") == app_name
    except Exception:
        return False


def _pause_before_exit(prompt: str = "\n  Press Enter to exit..."):
    """Keep a double-clicked console window open so the error can be read."""
    try:
        input(prompt)
    except EOFError:
        pass


# ---------------------------------------------------------------------------
# The server runs on its own, so closing this window costs nothing
# ---------------------------------------------------------------------------

# Passed to a second copy of this program, which becomes the server itself.
SERVER_ARG = "--server"


def _runtime_file() -> str:
    """Where a running server records the address it answers on."""
    return os.path.join(_project_root(), "data", "runtime.json")


def _write_runtime(url: str, port: int) -> None:
    try:
        os.makedirs(os.path.dirname(_runtime_file()), exist_ok=True)
        with open(_runtime_file(), "w", encoding="utf-8") as f:
            json.dump({"url": url, "port": port, "pid": os.getpid(), "started": time.time()}, f)
    except OSError:
        pass  # the probe falls back to the configured port


def _clear_runtime() -> None:
    try:
        os.remove(_runtime_file())
    except OSError:
        pass


def _running_instance(app_name: str, configured_url: str | None = None) -> str | None:
    """The address of a Local ATS already running on this PC, or ``None``.

    Started a second time - a double-click after the window was closed - the
    application should open the browser on the copy that is already working,
    not start a rival one.
    """
    candidates = []
    try:
        with open(_runtime_file(), "r", encoding="utf-8") as f:
            recorded = json.load(f).get("url")
            if recorded:
                candidates.append(recorded)
    except (OSError, json.JSONDecodeError, AttributeError):
        pass
    if configured_url and configured_url not in candidates:
        candidates.append(configured_url)

    for url in candidates:
        if _is_local_ats(url, app_name):
            return url
    return None


def _child_environment() -> dict:
    """This process's environment, minus what PyInstaller uses to find itself.

    A one-file build unpacks itself into a temporary folder and tells its own
    children where that is, so they reuse it instead of unpacking a second
    copy. That is the wrong thing here: the server outlives this window by
    design, and when this process ends PyInstaller deletes the folder, taking
    the frontend files with it. The server then keeps answering the API while
    every page it serves returns an error - the exact failure a user hits by
    following the "press Enter to close this window" it is told is safe.

    Cleared, the server unpacks its own copy and owns it for as long as it
    runs. The prefix is matched rather than three names listed, so a future
    PyInstaller that adds a fourth does not quietly reintroduce this.
    """
    environment = {
        key: value for key, value in os.environ.items()
        if not key.startswith("_PYI_") and key != "_MEIPASS2"
    }
    return environment


def _spawn_server() -> "subprocess.Popen[bytes]":
    """Start the server as its own process, detached from this window."""
    if getattr(sys, "frozen", False):
        command = [sys.executable, SERVER_ARG]
    else:
        command = [sys.executable, os.path.abspath(__file__), SERVER_ARG]

    kwargs: dict = {
        "cwd": _project_root(),
        "env": _child_environment(),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        # No console of its own, and no link to this one: closing this window,
        # or the whole console, leaves the server reading CVs.
        kwargs["creationflags"] = (
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        )
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(command, **kwargs)


def serve() -> None:
    """Be the server. Started by :func:`main` as a detached process."""
    from backend.core.config import get_settings, reset_settings_cache
    from backend.core.ports import browse_url, reserve_port

    reset_settings_cache()
    settings = get_settings()
    reservation = reserve_port(settings.host, settings.port)
    url = browse_url(settings.host, reservation.port)
    os.environ["ATS_RESOLVED_PORT"] = str(reservation.port)
    _write_runtime(url, reservation.port)

    import uvicorn

    server = uvicorn.Server(
        uvicorn.Config(
            "backend.main:app",
            host=settings.host,
            port=reservation.port,
            reload=False,
            log_level="info",
        )
    )
    try:
        # The socket that was checked is the one served, so nothing can take the
        # port in between.
        server.run(sockets=[reservation.sock])
    finally:
        _clear_runtime()


def _wait_for_server(process, url_hint: str, app_name: str, timeout: float = 180.0) -> str | None:
    """The address the new server answers on, or ``None`` if it never did."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return None  # it stopped before it was ready
        found = _running_instance(app_name, url_hint)
        if found:
            return found
        time.sleep(0.4)
    return None


def setup_ollama():
    """Ensure Ollama is installed, running, and has a suitable model.

    An install still on a retired default is moved to the model sized for this
    PC. The new model is only saved once it is really installed; if the download
    fails, the old model keeps working and the upgrade is retried next launch.
    """
    desired_model, replacing = choose_model()

    if not _ollama_exe():
        if not _install_ollama():
            return
        time.sleep(3)

    if not _ollama_reachable():
        _start_ollama()

    if not _ollama_reachable():
        print("    Ollama is not reachable. AI features will not work.")
        print("    Install Ollama from https://ollama.com and restart this app.")
        return

    installed = _get_installed_models()
    if not any(_model_matches(desired_model, m) for m in installed):
        if replacing:
            _banner(f"Upgrading the AI model from '{replacing}' to '{desired_model}' for more accurate results...")
        if _has_room_for(desired_model):
            if not _agree_to_download(desired_model):
                return
            _pull_model(desired_model)
            installed = _get_installed_models()
        else:
            # Too big for the free space: the most accurate smaller model that is
            # installed already or fits beats leaving AI features broken.
            for smaller in _smaller_models(desired_model):
                if any(_model_matches(smaller, m) for m in installed):
                    desired_model = smaller
                    break
                if _has_room_for(smaller):
                    print(f"    Using '{smaller}' instead, the most accurate model that fits the free space.")
                    if not _agree_to_download(smaller):
                        return
                    _pull_model(smaller)
                    installed = _get_installed_models()
                    desired_model = smaller
                    break

    if any(_model_matches(desired_model, m) for m in installed):
        persist_runtime_model(desired_model)
    elif replacing and any(_model_matches(replacing, m) for m in installed):
        print(f"    '{desired_model}' could not be installed, so '{replacing}' stays in use for now.")
        print("    The upgrade is tried again the next time Local ATS starts.")
    else:
        persist_runtime_model(desired_model)
        print(f"    WARNING: '{desired_model}' is not installed yet, so AI features will not work.")
        print(f"    Install it with:  ollama pull {desired_model}")


def main():
    _title("Local ATS - AI CV Screening")

    print()
    print("  " + "=" * 50)
    print("     Local ATS - AI CV Screening")
    print("     Automated Setup & Launch")
    print("  " + "=" * 50)

    from backend.core.config import get_settings, reset_settings_cache
    from backend.core.ports import browse_url

    reset_settings_cache()
    settings = get_settings()
    configured_url = browse_url(settings.host, settings.port)

    # Already working? Show it rather than starting a second copy.
    running = _running_instance(settings.app_name, configured_url)
    if running:
        _banner(f"Local ATS is already running. Opening {running}")
        webbrowser.open(running)
        print("    It keeps running in the background. To stop it: Settings > Stop Local ATS.")
        _pause_before_exit("\n  Press Enter to close this window (Local ATS keeps running)...")
        return

    setup_ollama()

    _banner("Starting Local ATS server...")

    # The server runs as its own process with no console attached, so this
    # window is only a starter: closing it, or closing it by accident while CVs
    # are being read, does not stop anything.
    reset_settings_cache()
    settings = get_settings()
    process = _spawn_server()
    url = _wait_for_server(process, browse_url(settings.host, settings.port), settings.app_name)

    if not url:
        print("\n  ERROR: Local ATS could not start.")
        print(f"  The log next to the program says why:  {os.path.join(_project_root(), 'logs', 'app.log')}")
        _pause_before_exit()
        sys.exit(1)

    _banner(f"Ready! Opening {url}")
    webbrowser.open(url)
    print("    Local ATS runs in the background, so reading CVs carries on even if")
    print("    this window is closed. Opening the program again brings the page back.")
    print("    To stop it:  Settings > Stop Local ATS.")
    _pause_before_exit("\n  Press Enter to close this window (Local ATS keeps running)...")


if __name__ == "__main__":
    # A second copy of this program, started detached by main(), is the server.
    if SERVER_ARG in sys.argv[1:]:
        serve()
    else:
        main()
