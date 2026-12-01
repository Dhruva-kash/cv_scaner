from __future__ import annotations

import json
import sys

import launcher


def test_resolve_default_model_prefers_runtime_then_env_then_file_then_fallback(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_MODEL", "llama3.2:3b")
    monkeypatch.setattr(launcher, "DEFAULT_MODEL", "qwen2.5:3b")

    runtime_file = tmp_path / "data" / "settings.json"
    runtime_file.parent.mkdir()
    runtime_file.write_text('{"llm": {"model": "llama3:latest"}}\n', encoding="utf-8")

    env_file = tmp_path / ".env"
    env_file.write_text("LLM_MODEL=qwen3:8b\n", encoding="utf-8")
    monkeypatch.setattr(launcher, "_project_root", lambda: str(tmp_path))

    assert launcher.resolve_default_model() == "llama3:latest"

    runtime_file.unlink()
    assert launcher.resolve_default_model() == "llama3.2:3b"

    monkeypatch.delenv("LLM_MODEL")
    assert launcher.resolve_default_model() == "qwen3:8b"

    env_file.write_text("", encoding="utf-8")
    assert launcher.resolve_default_model() == "qwen2.5:3b"


def test_persist_runtime_model_writes_app_settings(monkeypatch, tmp_path):
    # As the frozen exe: the backend reads data/settings.json next to LocalATS.exe
    # (config.BASE_DIR), never from PyInstaller's temporary _MEIPASS folder.
    target_dir = tmp_path / "dist"
    target_dir.mkdir()
    bundle_dir = tmp_path / "_MEI12345"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle_dir), raising=False)
    monkeypatch.setattr(sys, "executable", str(target_dir / "LocalATS.exe"))

    launcher.persist_runtime_model("qwen2.5:3b")

    settings_file = target_dir / "data" / "settings.json"
    assert settings_file.exists()
    assert not bundle_dir.exists()
    payload = json.loads(settings_file.read_text(encoding="utf-8"))
    assert payload["llm"]["model"] == "qwen2.5:3b"


class TestTheServerOutlivesTheLauncherWindow:
    """The launcher window closes on purpose; the server must survive it whole.

    A one-file build tells its children where it unpacked itself, so they share
    that folder rather than unpacking again. The server is meant to outlive the
    window, and when the window closes PyInstaller deletes the folder - taking
    the frontend with it. The API carries on answering while every page returns
    an error, which is what a user gets by following the "press Enter to close
    this window" the launcher prints.
    """

    def test_the_unpack_location_is_not_passed_to_the_server(self, monkeypatch):
        monkeypatch.setenv("_PYI_APPLICATION_HOME_DIR", r"C:\Temp\_MEI123456")
        monkeypatch.setenv("_PYI_ARCHIVE_FILE", r"C:\app\LocalATS.exe")
        monkeypatch.setenv("_PYI_PARENT_PROCESS_LEVEL", "1")
        monkeypatch.setenv("_MEIPASS2", r"C:\Temp\_MEI123456")

        environment = launcher._child_environment()

        assert "_PYI_APPLICATION_HOME_DIR" not in environment
        assert "_PYI_ARCHIVE_FILE" not in environment
        assert "_PYI_PARENT_PROCESS_LEVEL" not in environment
        assert "_MEIPASS2" not in environment

    def test_a_variable_a_later_pyinstaller_might_add_is_dropped_too(self, monkeypatch):
        # Matched on the prefix, so a fourth name does not reintroduce this.
        monkeypatch.setenv("_PYI_SOMETHING_NEW", "x")
        assert "_PYI_SOMETHING_NEW" not in launcher._child_environment()

    def test_the_rest_of_the_environment_is_handed_over(self, monkeypatch):
        # The server reads its settings from here, so this must not become a
        # bare environment.
        monkeypatch.setenv("LLM_MODEL", "qwen3:14b")
        monkeypatch.setenv("APP_PORT", "8742")
        monkeypatch.setenv("_PYI_ARCHIVE_FILE", "x")

        environment = launcher._child_environment()

        assert environment["LLM_MODEL"] == "qwen3:14b"
        assert environment["APP_PORT"] == "8742"
        assert len(environment) >= len(
            [k for k in __import__("os").environ if not k.startswith("_PYI_")]
        ) - 1

    def test_the_server_is_spawned_with_that_environment(self, monkeypatch, tmp_path):
        """A tripwire: the cleaned environment has to actually be passed."""
        monkeypatch.setenv("_PYI_APPLICATION_HOME_DIR", r"C:\Temp\_MEI123456")
        monkeypatch.setattr(launcher, "_project_root", lambda: str(tmp_path))

        captured = {}

        def fake_popen(command, **kwargs):
            captured["command"] = command
            captured["kwargs"] = kwargs
            return object()

        monkeypatch.setattr(launcher.subprocess, "Popen", fake_popen)
        launcher._spawn_server()

        assert "env" in captured["kwargs"], "the server inherited this window's environment"
        assert "_PYI_APPLICATION_HOME_DIR" not in captured["kwargs"]["env"]


class TestNothingIsInstalledWithoutBeingAsked:
    """The launcher used to fetch a program off the internet and run it silently.

    It downloaded OllamaSetup.exe into the temp folder and ran it with
    /VERYSILENT the first time anyone opened Local ATS - third-party software
    installed on someone's machine with no word to them, from a file nothing
    had checked. These tests hold the two halves of the fix: it has to be
    agreed to, and what arrives has to be vouched for before it runs.
    """

    def _no_network(self, monkeypatch):
        """Make every way out of the process fail loudly rather than act."""
        def refuse(*args, **kwargs):
            raise AssertionError("this should not have been reached")

        monkeypatch.setattr(launcher.urllib.request, "urlretrieve", refuse)
        monkeypatch.setattr(launcher.subprocess, "run", refuse)
        monkeypatch.setattr(launcher, "_download_bytes", lambda url: 1_200_000_000)

    def test_saying_no_downloads_nothing_and_runs_nothing(self, monkeypatch, capsys):
        self._no_network(monkeypatch)
        monkeypatch.setattr("builtins.input", lambda prompt="": "n")

        assert launcher._install_ollama() is False
        printed = capsys.readouterr().out
        assert "Nothing was downloaded" in printed
        assert "https://ollama.com/download" in printed

    def test_just_pressing_enter_is_not_consent(self, monkeypatch):
        """The installer question defaults to no, unlike the model question."""
        self._no_network(monkeypatch)
        monkeypatch.setattr("builtins.input", lambda prompt="": "")
        assert launcher._install_ollama() is False

    def test_no_console_to_ask_means_no(self, monkeypatch):
        """Started by a script, it reads EOF. Silence is not agreement."""
        self._no_network(monkeypatch)

        def eof(prompt=""):
            raise EOFError

        monkeypatch.setattr("builtins.input", eof)
        assert launcher._install_ollama() is False

    def test_what_is_about_to_happen_is_spelled_out(self, monkeypatch, capsys):
        self._no_network(monkeypatch)
        monkeypatch.setattr("builtins.input", lambda prompt="": "n")
        launcher._install_ollama()

        printed = capsys.readouterr().out
        assert launcher.OLLAMA_INSTALLER_URL in printed   # what is fetched
        assert "1.1 GB" in printed                        # and how big it is
        assert "signature" in printed                     # and that it is checked

    def test_an_unsigned_download_is_deleted_without_being_run(self, monkeypatch, capsys):
        monkeypatch.setattr("builtins.input", lambda prompt="": "y")
        monkeypatch.setattr(launcher, "_download_bytes", lambda url: None)
        monkeypatch.setattr(launcher.urllib.request, "urlretrieve",
                            lambda url, path: open(path, "wb").write(b"not really an installer"))
        monkeypatch.setattr(launcher, "_signature_of", lambda path: ("NotSigned", ""))

        ran = []
        monkeypatch.setattr(launcher.subprocess, "run", lambda *a, **k: ran.append(a))

        assert launcher._install_ollama() is False
        assert ran == [], "an unsigned installer was run"
        assert "STOPPED" in capsys.readouterr().out

    def test_a_signature_that_cannot_be_checked_is_not_a_pass(self, monkeypatch):
        monkeypatch.setattr("builtins.input", lambda prompt="": "y")
        monkeypatch.setattr(launcher, "_download_bytes", lambda url: None)
        monkeypatch.setattr(launcher.urllib.request, "urlretrieve",
                            lambda url, path: open(path, "wb").write(b"x"))
        monkeypatch.setattr(launcher, "_signature_of",
                            lambda path: ("NotChecked", "powershell is missing"))

        ran = []
        monkeypatch.setattr(launcher.subprocess, "run", lambda *a, **k: ran.append(a))
        assert launcher._install_ollama() is False
        assert ran == []

    def test_a_properly_signed_installer_is_run(self, monkeypatch, capsys):
        monkeypatch.setattr("builtins.input", lambda prompt="": "y")
        monkeypatch.setattr(launcher, "_download_bytes", lambda url: None)
        monkeypatch.setattr(launcher.urllib.request, "urlretrieve",
                            lambda url, path: open(path, "wb").write(b"installer"))
        monkeypatch.setattr(launcher, "_signature_of",
                            lambda path: ("Valid", "CN=Ollama Inc., O=Ollama Inc., C=US"))

        ran = []

        class Done:
            returncode = 0

        def record(command, **kwargs):
            ran.append(command)
            return Done()

        monkeypatch.setattr(launcher.subprocess, "run", record)
        assert launcher._install_ollama() is True
        assert ran and ran[0][1:] == ["/VERYSILENT", "/NORESTART"]
        assert "Ollama Inc." in capsys.readouterr().out

    def test_a_valid_signature_from_someone_else_asks_again(self, monkeypatch):
        answers = iter(["y", "n"])   # yes to install, no to an unexpected signer
        monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
        monkeypatch.setattr(launcher, "_download_bytes", lambda url: None)
        monkeypatch.setattr(launcher.urllib.request, "urlretrieve",
                            lambda url, path: open(path, "wb").write(b"installer"))
        monkeypatch.setattr(launcher, "_signature_of",
                            lambda path: ("Valid", "CN=Someone Else Ltd"))

        ran = []
        monkeypatch.setattr(launcher.subprocess, "run", lambda *a, **k: ran.append(a))
        assert launcher._install_ollama() is False
        assert ran == []

    def test_the_downloaded_file_is_not_left_behind(self, monkeypatch):
        """It goes to a folder of its own, which is removed either way."""
        import os

        seen = {}

        def capture(url, path):
            seen["path"] = path
            with open(path, "wb") as handle:
                handle.write(b"installer")

        monkeypatch.setattr("builtins.input", lambda prompt="": "y")
        monkeypatch.setattr(launcher, "_download_bytes", lambda url: None)
        monkeypatch.setattr(launcher.urllib.request, "urlretrieve", capture)
        monkeypatch.setattr(launcher, "_signature_of", lambda path: ("NotSigned", ""))
        monkeypatch.setattr(launcher.subprocess, "run", lambda *a, **k: None)

        launcher._install_ollama()
        assert not os.path.exists(seen["path"])
        assert not os.path.exists(os.path.dirname(seen["path"]))


class TestNoModelIsDownloadedWithoutBeingAsked:
    """Several gigabytes over somebody's own connection is worth a question."""

    def test_declining_pulls_nothing(self, monkeypatch, capsys):
        monkeypatch.setattr("builtins.input", lambda prompt="": "n")
        monkeypatch.setattr(launcher, "_download_size_gb", lambda model: 9.0)

        assert launcher._agree_to_download("qwen3:14b") is False
        printed = capsys.readouterr().out
        assert "9 GB" in printed
        assert "ollama pull qwen3:14b" in printed

    def test_enter_accepts_because_the_size_was_stated(self, monkeypatch, capsys):
        monkeypatch.setattr("builtins.input", lambda prompt="": "")
        monkeypatch.setattr(launcher, "_download_size_gb", lambda model: 9.0)

        assert launcher._agree_to_download("qwen3:14b") is True
        assert "9 GB" in capsys.readouterr().out

    def test_setup_does_not_pull_a_refused_model(self, monkeypatch):
        monkeypatch.setattr(launcher, "choose_model", lambda: ("qwen3:14b", None))
        monkeypatch.setattr(launcher, "_ollama_exe", lambda: "C:/ollama.exe")
        monkeypatch.setattr(launcher, "_ollama_reachable", lambda: True)
        monkeypatch.setattr(launcher, "_get_installed_models", lambda: [])
        monkeypatch.setattr(launcher, "_has_room_for", lambda model: True)
        monkeypatch.setattr(launcher, "_agree_to_download", lambda model: False)

        def refuse(model):
            raise AssertionError("the model was pulled after being declined")

        def never_recorded(model):
            raise AssertionError("a model that was never fetched was recorded as in use")

        monkeypatch.setattr(launcher, "_pull_model", refuse)
        monkeypatch.setattr(launcher, "persist_runtime_model", never_recorded)
        launcher.setup_ollama()

    def test_setup_stops_when_ollama_itself_was_declined(self, monkeypatch):
        monkeypatch.setattr(launcher, "choose_model", lambda: ("qwen3:14b", None))
        monkeypatch.setattr(launcher, "_ollama_exe", lambda: None)
        monkeypatch.setattr(launcher, "_install_ollama", lambda: False)

        def refuse(*args, **kwargs):
            raise AssertionError("it carried on after the install was declined")

        monkeypatch.setattr(launcher, "_start_ollama", refuse)
        monkeypatch.setattr(launcher, "_get_installed_models", refuse)
        launcher.setup_ollama()
