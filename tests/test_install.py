import sys

import install


def test_install_log_captures_output(tmp_path, monkeypatch):
    log_path = tmp_path / "logs" / "install.log"
    monkeypatch.setattr(sys, "stdout", sys.stdout)
    monkeypatch.setattr(sys, "stderr", sys.stderr)
    log = install.start_log(log_path)
    try:
        print("krok testowy")
        code = install.run([sys.executable, "-c", "print('wyjście procesu zażółć')"])
    finally:
        sys.stdout, sys.stderr = sys.__stdout__, sys.__stderr__
        log.close()
    text = log_path.read_text(encoding="utf-8")
    assert code == 0 and "===== install.py" in text
    assert "krok testowy" in text and "wyjście procesu zażółć" in text
