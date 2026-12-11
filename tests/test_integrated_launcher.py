import pytest

from backend.run_integrated import server_options


def test_integrated_launcher_defaults_to_loopback():
    assert server_options({}) == {"host": "127.0.0.1", "port": 8000}


def test_integrated_launcher_rejects_lan_without_explicit_opt_in():
    with pytest.raises(ValueError, match="SCRAPESCOUT_ALLOW_LAN"):
        server_options({"SCRAPESCOUT_BIND_HOST": "192.168.1.20"})


def test_integrated_launcher_rejects_wildcard_credentialed_cors():
    with pytest.raises(ValueError, match="wildcard CORS"):
        server_options({"FRONTEND_ORIGINS": "*"})


def test_integrated_launcher_requires_private_ip_tls_and_https_origins(tmp_path):
    cert = tmp_path / "certificate.pem"
    key = tmp_path / "private-key.pem"
    cert.write_text("test certificate")
    key.write_text("test key")
    base = {
        "SCRAPESCOUT_BIND_HOST": "192.168.1.20",
        "SCRAPESCOUT_BIND_PORT": "8443",
        "SCRAPESCOUT_ALLOW_LAN": "true",
        "SCRAPESCOUT_TLS_CERT_FILE": str(cert),
        "SCRAPESCOUT_TLS_KEY_FILE": str(key),
        "FRONTEND_ORIGINS": "https://192.168.1.20:3000",
    }
    options = server_options(base)
    assert options["host"] == "192.168.1.20"
    assert options["port"] == 8443
    assert options["ssl_certfile"] == str(cert)
    assert options["ssl_keyfile"] == str(key)

    base["FRONTEND_ORIGINS"] = "http://192.168.1.20:3000"
    with pytest.raises(ValueError, match="requires HTTPS"):
        server_options(base)
