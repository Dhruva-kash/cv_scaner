"""Tesseract inside the exe: what gets bundled, and which copy wins.

The thing these guard is a silent regression where the exe stops carrying
Tesseract, or carries it and then ignores it in favour of whatever the machine
happens to have installed. Both would pass every other test in this suite and
both would only show up on a tester's bare PC.
"""
import os
import sys



from backend.services.ocr import bundle, engine


class TestWhereTheBundledCopyIs:
    """The runtime half: finding the copy, and only when there is one."""

    def test_an_unfrozen_run_has_no_bundled_copy(self):
        # Running from source, there is no bundle to find and nothing should be
        # invented. This is the state every test in this suite runs in.
        assert not getattr(sys, "frozen", False)
        assert bundle.bundled_binary() is None
        assert bundle.bundled_tessdata() is None

    def test_a_frozen_run_finds_the_copy_beside_itself(self, tmp_path, monkeypatch):
        folder = tmp_path / bundle.BUNDLE_DIR
        folder.mkdir()
        binary = folder / bundle.BINARY_NAME
        binary.write_bytes(b"not really a binary")
        (folder / "tessdata").mkdir()

        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)

        assert bundle.bundled_binary() == str(binary)
        assert bundle.bundled_tessdata() == str(tmp_path / bundle.TESSDATA_DIR)

    def test_a_frozen_build_without_tesseract_says_so(self, tmp_path, monkeypatch):
        # A build made on a machine that had no Tesseract is a legitimate
        # build; it must report nothing rather than point at a missing file.
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)

        assert bundle.bundled_binary() is None
        assert bundle.bundled_tessdata() is None


class TestWhatGetsBundled:
    """The build half, run against whatever this machine actually has."""

    def test_the_file_list_is_self_consistent(self):
        binaries, datas = bundle.collect_for_build()
        root = bundle.installation()

        if root is None:
            # No Tesseract here: the build must still be possible.
            assert binaries == []
            assert datas == []
            return

        sources = [src for src, _ in binaries]
        assert os.path.join(root, bundle.BINARY_NAME) in sources

        # Every destination is inside the bundle folder, so nothing can land on
        # top of a DLL the application carries itself.
        for _, destination in binaries:
            assert destination == bundle.BUNDLE_DIR
        for _, destination in datas:
            assert destination in (bundle.TESSDATA_DIR, bundle.DOC_DIR)

        # Every source exists, and none is listed twice.
        for src, _ in binaries + datas:
            assert os.path.isfile(src), src
        names = [os.path.basename(src).lower() for src, _ in binaries]
        assert len(names) == len(set(names))

    def test_the_language_data_and_the_licence_travel_with_it(self):
        _, datas = bundle.collect_for_build()
        if not datas:
            # Nothing to carry only if there is nothing installed to carry.
            assert bundle.installation() is None
            return

        tessdata = [
            os.path.basename(src) for src, dst in datas if dst == bundle.TESSDATA_DIR
        ]
        assert "eng.traineddata" in tessdata

        # Apache 2.0 requires the licence to travel with a redistributed copy.
        licences = [os.path.basename(src) for src, dst in datas if dst == bundle.DOC_DIR]
        assert "LICENSE" in licences

    def test_only_the_libraries_it_loads_are_taken(self):
        root = bundle.installation()
        if root is None:
            return

        taken = {os.path.basename(path).lower() for path in bundle.required_libraries(root)}
        beside = {
            name.lower() for name in os.listdir(root) if name.lower().endswith(".dll")
        }

        assert taken, "the import walk found nothing, which cannot be right"
        assert taken <= beside
        # The folder carries the training and rendering tools too. If this ever
        # stops holding, the walk has started sweeping the whole folder in.
        assert len(taken) < len(beside)

    def test_the_spec_bundles_what_this_module_says_to(self):
        spec = open(
            os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "localats.spec"),
            encoding="utf-8",
        ).read()
        assert "collect_for_build()" in spec
        assert "extra_binaries + tesseract_binaries" in spec
        assert "extra_datas + tesseract_datas" in spec


class TestWhichCopyWins:
    """The resolution order, which decides what a tester's PC actually runs."""

    def setup_method(self):
        engine._tesseract_checked = False
        engine._tesseract_available = False
        engine._tesseract_source = "none"

    teardown_method = setup_method

    def test_a_configured_binary_beats_the_bundled_one(self, tmp_path, monkeypatch):
        chosen = tmp_path / "mine" / bundle.BINARY_NAME
        chosen.parent.mkdir()
        chosen.write_bytes(b"")

        monkeypatch.setattr(bundle, "bundled_binary", lambda: "C:\\bundled\\tesseract.exe")
        recorded = {}

        class FakePytesseract:
            class pytesseract:  # noqa: N801 - mirrors the real module's shape
                tesseract_cmd = ""

            @staticmethod
            def get_tesseract_version():
                recorded["ran"] = FakePytesseract.pytesseract.tesseract_cmd
                return "5.5.3"

        monkeypatch.setitem(sys.modules, "pytesseract", FakePytesseract)

        settings = engine.get_settings().ocr
        monkeypatch.setattr(settings, "tesseract_cmd", str(chosen))
        monkeypatch.setattr(engine, "get_settings", lambda: type("S", (), {"ocr": settings})())

        assert engine._resolve_tesseract() is True
        assert recorded["ran"] == str(chosen)
        assert engine._tesseract_source == "configured"

    def test_the_bundled_one_beats_whatever_is_installed(self, tmp_path, monkeypatch):
        bundled = tmp_path / "inside" / bundle.BINARY_NAME
        bundled.parent.mkdir()
        bundled.write_bytes(b"")
        tessdata = tmp_path / "inside" / "tessdata"
        tessdata.mkdir()

        monkeypatch.setattr(bundle, "bundled_binary", lambda: str(bundled))
        monkeypatch.setattr(bundle, "bundled_tessdata", lambda: str(tessdata))
        # Something installed and on PATH, which must lose.
        monkeypatch.setattr(engine.shutil, "which", lambda name: "C:\\installed\\tesseract.exe")
        monkeypatch.delenv("TESSDATA_PREFIX", raising=False)

        recorded = {}

        class FakePytesseract:
            class pytesseract:  # noqa: N801
                tesseract_cmd = ""

            @staticmethod
            def get_tesseract_version():
                recorded["ran"] = FakePytesseract.pytesseract.tesseract_cmd
                return "5.5.3"

        monkeypatch.setitem(sys.modules, "pytesseract", FakePytesseract)

        settings = engine.get_settings().ocr
        monkeypatch.setattr(settings, "tesseract_cmd", "")
        monkeypatch.setattr(engine, "get_settings", lambda: type("S", (), {"ocr": settings})())

        assert engine._resolve_tesseract() is True
        assert recorded["ran"] == str(bundled)
        assert engine._tesseract_source == "bundled"
        # The bundled copy keeps its language data somewhere no stock Tesseract
        # would look, so it has to be pointed at it.
        assert os.environ["TESSDATA_PREFIX"] == str(tessdata)

    def test_an_existing_tessdata_setting_is_left_alone(self, tmp_path, monkeypatch):
        bundled = tmp_path / "inside" / bundle.BINARY_NAME
        bundled.parent.mkdir()
        bundled.write_bytes(b"")
        (tmp_path / "inside" / "tessdata").mkdir()

        monkeypatch.setattr(bundle, "bundled_binary", lambda: str(bundled))
        monkeypatch.setenv("TESSDATA_PREFIX", "D:\\my-own-languages")

        class FakePytesseract:
            class pytesseract:  # noqa: N801
                tesseract_cmd = ""

            @staticmethod
            def get_tesseract_version():
                return "5.5.3"

        monkeypatch.setitem(sys.modules, "pytesseract", FakePytesseract)

        settings = engine.get_settings().ocr
        monkeypatch.setattr(settings, "tesseract_cmd", "")
        monkeypatch.setattr(engine, "get_settings", lambda: type("S", (), {"ocr": settings})())

        assert engine._resolve_tesseract() is True
        assert os.environ["TESSDATA_PREFIX"] == "D:\\my-own-languages"

    def test_the_status_says_where_the_binary_came_from(self, monkeypatch):
        monkeypatch.setattr(engine, "_resolve_tesseract", lambda: True)
        monkeypatch.setattr(engine, "_paddle_available", lambda: False)
        monkeypatch.setattr(engine, "_windows_ocr_available", lambda: False)

        engine._tesseract_source = "bundled"
        status = engine.ocr_availability()
        assert status["tesseract_source"] == "bundled"
        assert "nothing needs installing" in status["install_hint"]

        engine._tesseract_source = "installed"
        status = engine.ocr_availability()
        assert status["tesseract_source"] == "installed"
        assert "Install Tesseract" in status["install_hint"]
