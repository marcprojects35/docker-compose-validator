"""Testes do docker-compose-validator.

Rode com: python -m pytest test_docker_compose_validator.py
"""
import sys
from pathlib import Path

for _candidate in (Path(__file__).resolve().parent,
                   Path(__file__).resolve().parent.parent):
    if str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))

from docker_compose_validator import main, validate

VALID = {
    "services": {
        "api": {
            "build": ".",
            "ports": ["8080:8000"],
            "depends_on": ["db"],
            "environment": {"DATABASE_URL": "postgres://db:5432/app"},
            "networks": ["backend"],
        },
        "db": {
            "image": "postgres:16",
            "volumes": ["pgdata:/var/lib/postgresql/data"],
            "networks": ["backend"],
            "restart": "unless-stopped",
        },
    },
    "networks": {"backend": None},
    "volumes": {"pgdata": None},
}


def messages(doc):
    return [str(i) for i in validate(doc)]


def test_valid_file_has_no_issues():
    assert validate(VALID) == []


def test_duplicate_host_port_is_an_error():
    doc = {"services": {
        "api": {"image": "app:1", "ports": ["8080:80"]},
        "web": {"image": "nginx", "ports": ["127.0.0.1:8080:80"]},
    }}
    assert any("já usada pelo serviço 'api'" in m for m in messages(doc))


def test_depends_on_missing_service():
    doc = {"services": {"api": {"image": "app:1", "depends_on": ["cache"]}}}
    assert any("'cache' não existe" in m for m in messages(doc))


def test_service_without_image_or_build():
    doc = {"services": {"api": {"ports": ["8080:80"]}}}
    assert any("sem 'image' e sem 'build'" in m for m in messages(doc))


def test_undeclared_network_and_volume():
    doc = {"services": {"api": {
        "image": "app:1", "networks": ["backend"],
        "volumes": ["dados:/data", "./local:/local"],
    }}}
    found = messages(doc)
    assert any("'backend' não está declarado" in m for m in found)
    assert any("'dados' não está declarado" in m for m in found)
    assert not any("./local" in m for m in found)  # bind mount não declara


def test_invalid_restart_and_port_format():
    doc = {"services": {"api": {
        "image": "app:1", "restart": "sometimes", "ports": ["http:80"],
    }}}
    found = messages(doc)
    assert any("política inválida" in m for m in found)
    assert any("formato inválido" in m for m in found)


def test_cli_exit_codes(tmp_path):
    good = tmp_path / "docker-compose.yml"
    good.write_text("services:\n  api:\n    image: app:1\n", encoding="utf-8")
    assert main([str(good)]) == 0

    bad = tmp_path / "bad.yml"
    bad.write_text("services:\n  api:\n    ports: ['8080:80']\n", encoding="utf-8")
    assert main([str(bad)]) == 1
    assert main([str(tmp_path / "nao-existe.yml")]) == 2
