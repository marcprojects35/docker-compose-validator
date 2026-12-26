#!/usr/bin/env python3
"""Valida um docker-compose.yml antes de você subir a stack.

O `docker compose config` confirma que o YAML parseia. Ele não avisa que
dois serviços disputam a mesma porta do host, que o `depends_on` aponta
para um serviço que não existe, ou que a rede citada nunca foi declarada.
Esses erros só aparecem no `up`, no meio do deploy. Esta ferramenta pega
esse tipo de problema de forma estática, sem precisar do Docker rodando:
você roda no seu terminal ou no CI e recebe erro com endereço
(`services.api.ports[0]`) em vez de stack trace.

Uso:
    python docker_compose_validator.py docker-compose.yml
    python docker_compose_validator.py compose.yaml --strict
    python docker_compose_validator.py docker-compose.yml --json

Código de saída: 0 = válido, 1 = erro de validação (ou aviso, com
--strict), 2 = arquivo ilegível ou YAML inválido.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

# Chaves de topo que o Compose conhece. Qualquer outra é quase sempre
# erro de digitação ("service:" no singular, por exemplo).
TOP_LEVEL_KEYS = {
    "name", "services", "networks", "volumes", "configs", "secrets",
    "include", "extensions", "x-", "version",
}

RESTART_POLICIES = {"no", "always", "on-failure", "unless-stopped"}

# "8080:80", "127.0.0.1:8080:80", "8080:80/udp", "80" (só container).
PORT_RE = re.compile(
    r"^(?:(?P<host_ip>\d+\.\d+\.\d+\.\d+|\[[0-9a-fA-F:]+\]):)?"
    r"(?:(?P<host_port>\d+)(?:-(?P<host_end>\d+))?:)?"
    r"(?P<container_port>\d+)(?:-(?P<container_end>\d+))?"
    r"(?:/(?P<protocol>tcp|udp|sctp))?$"
)


@dataclass
class Issue:
    level: str  # "erro" ou "aviso"
    where: str
    message: str

    def __str__(self) -> str:
        return f"{self.level}: {self.where}: {self.message}"


def _is_port(value: int) -> bool:
    return 1 <= value <= 65535


def check_ports(name: str, service: dict, host_ports: dict, issues: list[Issue]) -> None:
    ports = service.get("ports")
    if ports is None:
        return
    if not isinstance(ports, list):
        issues.append(Issue("erro", f"services.{name}.ports",
                            "precisa ser uma lista, ex.: [\"8080:80\"]"))
        return
    for i, entry in enumerate(ports):
        where = f"services.{name}.ports[{i}]"
        # Forma longa: {target: 80, published: 8080, protocol: tcp}
        if isinstance(entry, dict):
            target, published = entry.get("target"), entry.get("published")
            if not isinstance(target, int) or not _is_port(target):
                issues.append(Issue("erro", where,
                                    "forma longa precisa de 'target' válido (1-65535)"))
                continue
            if published is not None:
                try:
                    published = int(published)
                except (TypeError, ValueError):
                    issues.append(Issue("erro", where, f"'published' inválido: {published!r}"))
                    continue
                _claim_host_port(published, entry.get("protocol", "tcp"),
                                 name, where, host_ports, issues)
            continue
        match = PORT_RE.match(str(entry).strip())
        if not match:
            issues.append(Issue("erro", where,
                                f"formato inválido: {entry!r} (esperado \"host:container\")"))
            continue
        container = int(match["container_port"])
        if not _is_port(container):
            issues.append(Issue("erro", where, f"porta do container fora do intervalo: {container}"))
        if match["host_port"]:
            host = int(match["host_port"])
            if not _is_port(host):
                issues.append(Issue("erro", where, f"porta do host fora do intervalo: {host}"))
                continue
            _claim_host_port(host, match["protocol"] or "tcp",
                             name, where, host_ports, issues)


def _claim_host_port(port: int, protocol: str, service: str, where: str,
                     host_ports: dict, issues: list[Issue]) -> None:
    """Duas services na mesma porta do host: o segundo `up` quebra."""
    key = (port, protocol)
    owner = host_ports.get(key)
    if owner and owner != service:
        issues.append(Issue(
            "erro", where,
            f"porta {port}/{protocol} do host já usada pelo serviço '{owner}'"))
    else:
        host_ports[key] = service


def check_depends_on(name: str, service: dict, services: dict, issues: list[Issue]) -> None:
    depends = service.get("depends_on")
    if depends is None:
        return
    if isinstance(depends, dict):
        targets = list(depends)
    elif isinstance(depends, list):
        targets = depends
    else:
        issues.append(Issue("erro", f"services.{name}.depends_on",
                            "precisa ser lista ou mapa de serviços"))
        return
    for target in targets:
        if target == name:
            issues.append(Issue("erro", f"services.{name}.depends_on",
                                "serviço não pode depender dele mesmo"))
        elif target not in services:
            issues.append(Issue("erro", f"services.{name}.depends_on",
                                f"serviço '{target}' não existe neste arquivo"))


def check_references(name: str, service: dict, doc: dict, issues: list[Issue]) -> None:
    """Rede/volume citado no serviço precisa estar declarado no topo."""
    for kind in ("networks", "volumes"):
        declared = doc.get(kind) or {}
        cited = service.get(kind)
        if cited is None:
            continue
        if kind == "networks" and isinstance(cited, dict):
            cited = list(cited)
        if not isinstance(cited, list):
            issues.append(Issue("erro", f"services.{name}.{kind}",
                                "precisa ser uma lista"))
            continue
        for item in cited:
            # Volume: "dados:/var/lib" cita o nome antes dos dois-pontos;
            # caminho absoluto ou relativo é bind mount, não volume nomeado.
            ref = str(item).split(":")[0] if kind == "volumes" else str(item)
            if kind == "volumes" and (ref.startswith((".", "/", "~")) or "/" in ref):
                continue
            if ref not in declared:
                issues.append(Issue(
                    "erro", f"services.{name}.{kind}",
                    f"'{ref}' não está declarado em '{kind}:' no topo do arquivo"))


def validate(doc) -> list[Issue]:
    issues: list[Issue] = []
    if not isinstance(doc, dict):
        return [Issue("erro", "<raiz>", "o arquivo precisa ser um mapa YAML")]
    for key in doc:
        if key not in TOP_LEVEL_KEYS and not str(key).startswith("x-"):
            issues.append(Issue("aviso", str(key),
                                "chave de topo desconhecida (erro de digitação?)"))
    if "version" in doc:
        issues.append(Issue("aviso", "version",
                            "obsoleta no Compose atual; pode remover"))
    services = doc.get("services")
    if not isinstance(services, dict) or not services:
        issues.append(Issue("erro", "services",
                            "nenhum serviço declarado; nada para subir"))
        return issues

    host_ports: dict = {}
    container_names: dict = {}
    for name, service in services.items():
        where = f"services.{name}"
        if not isinstance(service, dict):
            issues.append(Issue("erro", where, "precisa ser um mapa de opções"))
            continue
        if not service.get("image") and not service.get("build"):
            issues.append(Issue("erro", where,
                                "sem 'image' e sem 'build': o Compose não sabe o que rodar"))
        restart = service.get("restart")
        if restart is not None and str(restart).split(":")[0] not in RESTART_POLICIES:
            issues.append(Issue("erro", f"{where}.restart",
                                f"política inválida: {restart!r} "
                                f"(use {', '.join(sorted(RESTART_POLICIES))})"))
        cname = service.get("container_name")
        if cname:
            if cname in container_names:
                issues.append(Issue("erro", f"{where}.container_name",
                                    f"'{cname}' já usado pelo serviço "
                                    f"'{container_names[cname]}'"))
            container_names[cname] = name
            issues.append(Issue("aviso", f"{where}.container_name",
                                "nome fixo impede escalar o serviço com --scale"))
        env = service.get("environment")
        if env is not None and not isinstance(env, (list, dict)):
            issues.append(Issue("erro", f"{where}.environment",
                                "precisa ser lista (CHAVE=valor) ou mapa"))
        health = service.get("healthcheck")
        if isinstance(health, dict) and not health.get("test"):
            issues.append(Issue("aviso", f"{where}.healthcheck",
                                "sem 'test', o healthcheck nunca marca saudável"))
        check_ports(name, service, host_ports, issues)
        check_depends_on(name, service, services, issues)
        check_references(name, service, doc, issues)
    return issues


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Valida um docker-compose.yml antes de você subir a stack.")
    parser.add_argument("file", help="caminho do docker-compose.yml")
    parser.add_argument("--strict", action="store_true",
                        help="avisos também fazem a validação falhar")
    parser.add_argument("--json", action="store_true",
                        help="imprime o resultado em JSON (para o seu CI)")
    args = parser.parse_args(argv)

    path = Path(args.file)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"erro: não consegui ler {path}: {exc.strerror}", file=sys.stderr)
        return 2
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        print(f"erro: YAML inválido em {path}: {exc}", file=sys.stderr)
        return 2

    issues = validate(doc)
    errors = [i for i in issues if i.level == "erro"]
    warnings = [i for i in issues if i.level == "aviso"]
    failed = bool(errors) or (args.strict and bool(warnings))

    if args.json:
        print(json.dumps({
            "file": str(path), "valid": not failed,
            "errors": [vars(i) for i in errors],
            "warnings": [vars(i) for i in warnings],
        }, ensure_ascii=False, indent=2))
    else:
        for issue in issues:
            print(issue)
        services = (doc.get("services") or {}) if isinstance(doc, dict) else {}
        if failed:
            print(f"inválido: {path} — {len(errors)} erro(s), {len(warnings)} aviso(s)")
        else:
            print(f"ok: {path} válido — {len(services)} serviço(s), "
                  f"{len(warnings)} aviso(s)")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
