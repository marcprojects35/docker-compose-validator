# docker-compose-validator

Valida o seu `docker-compose.yml` **antes** de você subir a stack — sem
precisar do Docker rodando.

## O problema

O `docker compose config` confirma que o YAML parseia. Ele não avisa que
dois serviços disputam a mesma porta do host, que o seu `depends_on`
aponta para um serviço que não existe, ou que a rede citada nunca foi
declarada. Esses erros só aparecem no `up`, no meio do deploy, com a
stack pela metade.

Esta ferramenta faz a checagem estática que falta: você roda no seu
terminal ou no CI e recebe o erro com endereço
(`services.api.ports[0]`), não um stack trace.

## Uso

```bash
pip install -r requirements.txt

python docker_compose_validator.py docker-compose.yml
python docker_compose_validator.py compose.yaml --strict   # aviso também falha
python docker_compose_validator.py docker-compose.yml --json  # para o seu CI
```

Exemplo de saída com problema:

```text
erro: services.web.ports[0]: porta 8080/tcp do host já usada pelo serviço 'api'
erro: services.api.depends_on: serviço 'cache' não existe neste arquivo
inválido: docker-compose.yml — 2 erro(s), 0 aviso(s)
```

Código de saída: `0` válido, `1` erro de validação (ou aviso, com
`--strict`), `2` arquivo ilegível ou YAML inválido. É o contrato que o
seu pipeline precisa para barrar o merge.

## O que é checado

- Serviço sem `image` e sem `build` — o Compose não sabe o que rodar.
- **Porta do host duplicada** entre serviços (forma curta e forma longa),
  formato de porta inválido e porta fora de 1–65535.
- `depends_on` para serviço inexistente ou para ele mesmo.
- Rede e volume nomeado citados no serviço mas **não declarados** no topo
  do arquivo (bind mount `./local:/local` não precisa declarar).
- `container_name` duplicado, e aviso de que nome fixo impede `--scale`.
- Política de `restart` inválida, `environment` no tipo errado,
  `healthcheck` sem `test`, chave de topo desconhecida (erro de
  digitação) e `version:` obsoleta.

## Decisões técnicas

- **Estático, sem Docker.** A validação lê só o arquivo. Isso deixa a
  ferramenta rodar em qualquer CI, inclusive onde o daemon não existe —
  que é exatamente onde você quer barrar o erro.
- **Erro x aviso.** O que quebra o `up` é erro. O que só atrapalha
  depois (`container_name` fixo, `version:` antiga) é aviso, e você
  decide com `--strict` se aviso barra o seu pipeline.
- **Trade-off assumido:** ela não resolve `extends`, `include` nem
  interpolação de `${VAR}` — valida o arquivo que você escreveu, não o
  resultado final mesclado. Para isso, o `docker compose config`
  continua sendo a fonte. As duas ferramentas se complementam.

## Testes

```bash
python -m pytest test_docker_compose_validator.py
```
