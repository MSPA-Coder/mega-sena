# MegaSena — guia de trabalho

<!-- comum: início. Cópia de _manutencao/compartilhados/AGENTS-comum.md; mude lá e rode sincronizar.py --aplicar. -->
## Regras comuns aos repositórios

**Escopo.** Confirme o checkout e leia a seção de validação deste projeto.
Em tarefas que cruzam repositórios, confira o guia de cada lado do contrato.
Use a documentação do assunto e o código que implementa a regra para resolver
divergências. Relatórios datados registram o estado observado naquela data.

**Autorização.** Deploy, publicação, alterações no VPS e exclusão de dados,
volumes ou backups exigem autorização do mantenedor. Respeite o escopo já
autorizado. Consultas de leitura pertinentes à tarefa e decisões técnicas
reversíveis estão incluídas. Não exponha dados privados nas consultas.

**Entrega.** Valide conforme a seção “Validação”. Em projetos com remoto,
use branch temporária e PR para a main. Aguarde a CI aplicável passar antes
do merge e remova a branch integrada. Dependabot segue por PR com revisão
e merge manual. Preserve o histórico da main, sem push forçado ou rebase.
Respeite pedidos de trabalho local. Informe comandos, resultados e pendências.
A exceção de desenvolvimento contínuo vale apenas para o site Villa Rica,
conforme o guia local. Deploy continua sujeito a autorização.

**Dados e dependências.** Identifique a origem dos dados e o alvo da operação.
Só trate como descartável o ambiente de teste identificado pelo projeto.
Guarde segredos fora do Git. Preserve o sigilo em documentos, código, imagens,
logs, diffs e relatórios.
Ao ampliar a faixa de uma dependência, preserve o piso verificado até haver
evidência de incompatibilidade.
Diante de alerta, confira a versão efetivamente resolvida no lock ou nas
constraints. Atualize e valide no ambiente do projeto. Registre motivo e data
de qualquer exceção.

**Testes.** Consulte `docs/TESTES.md` onde existir. Se um teste falhar, confronte
o resultado com o contrato e corrija o código, o teste ou o ambiente conforme a
causa. Execute em sequência as verificações que recriam o mesmo banco ou serviço.

**Manutenção dos guias.** Edite a fonte canônica dos arquivos compartilhados e
use o procedimento de conferência e aplicação em
`_manutencao/compartilhados/README.md`. No guia local, registre limites,
armadilhas, comandos e decisões próprias. Uma decisão com alternativas cabe
em ADR com a linha `Estado:`. Acima de 900 palavras locais, revise a concisão.

**Deploy no VPS1.** Com autorização específica, `~/deploy.sh <app>` atualiza
o checkout por fast-forward e verifica `/health`. Sites estáticos usam o checkout
diretamente. Nos apps com contêineres, o script monta as imagens ou usa a imagem
validada do Wealthfolio quando disponível. Se a nova versão falhar na sonda,
o script tenta voltar à anterior. A reversão de código não desfaz migrações
nem dados. Edite o código no repositório de origem. Em apps com imagem,
valide as bases novas localmente antes de executar `--refresh` a pedido do
mantenedor. A opção reconstrói a versão que já está no ar.

**Dados de produção.** Antes de mudança destrutiva, migração que transforma
dados ou conversão, faça um dump novo com `~/backup-db.sh --forcar` no VPS e
confira-o no catálogo do BackupRestore. O agente de sincronização exige o
checksum produzido pelo procedimento oficial.
<!-- comum: fim -->

## O sistema

Aplicação Flask para importar resultados da Mega-Sena, consultar estatísticas e
organizar apostas. Uso individual do mantenedor, local e no VPS
(`https://megasena-mspa.duckdns.org`, deploy `~/deploy.sh megasena`).
Frequências e filtros descrevem os concursos carregados: não são previsão, e a
interface não deve sugerir o contrário.

Faz parte da frota com o ControleBancario e o ControleRendaVariavel: mesmo
SharedAuth, mesmo formato de Compose e de `quality`. Divergir é permitido
quando for escolha consciente; o que der certo aqui pode ir para os outros.

Leia só o documento do assunto da mudança: `docs/business-rules.md`
(concursos, apostas, fechamentos), `docs/architecture.md` (camadas e
persistência), `docs/development.md` (ambiente, mypy, navegador),
`docs/deployment-vps.md` (VPS e dados), `docs/travas.md` (locks e o que os
cobre) e `docs/adr/` (decisões).

## Validação

```powershell
.\scripts\quality.ps1
```

Roda (passos em `scripts/quality.passos`) Ruff, mypy estrito e pytest contra um `postgres-teste` recriado vazio a
cada execução, o que também prova a cadeia inteira de migrações. Rode antes de
todo commit de código. O mypy cobre os arquivos de `tool.mypy.files` no
`pyproject.toml` e cresce por fronteira, sem ignore em massa.

- Mudança visível: suba a pilha e percorra a tela ou o fluxo alterado.
- Só documentação: `git diff --check` e
  a conferência em Docker do guia de arquivos compartilhados.
- Docker ou dependência: também subir a pilha (`up --build -d`) e conferir
  `/health`.
- Autenticação, sessão, autorização, CSRF ou proxy: login, logout e uma
  operação mutante.
- Mudança persistente: `upgrade` e `downgrade` da revisão alterada.
- JS que afeta aposta ou confirmação: o runner de navegador de
  `compose.browser.yaml` (comandos em `docs/development.md`).

## Limites que o código não mostra sozinho

- A transação cobre o caso de uso inteiro que grava; regra reutilizável fica
  fora das rotas.
- `create_app()` não toca no banco. Migração é o serviço `migrate`, com papel
  administrativo; o `app` conecta como `mega_sena_app` (só DML) e recusa
  superusuário. Toda mudança persistente ganha revisão Alembic nova; revisão
  aplicável não se reescreve, e `stamp` ou `create_all()` não servem de
  bootstrap. Banco novo pode ficar sem linhas de configuração: a aplicação usa
  os padrões até a primeira gravação, então não crie seed para isso.
- Toda rota exige sessão, salvo a lista explícita `PUBLIC_ENDPOINTS`; escrita
  exige CSRF.
- As `CHECK constraints` de `Draw` garantem os valores derivados das dezenas:
  não duplique com reparo silencioso em Python.
- Aposta só é gravada depois da confirmação; normalização, deduplicação e
  gravação ficam no servidor. A importação de XLSX é atômica e mantém os
  limites de tamanho.
- Apostas, padrões de geração e tema são de cada conta, sem exceção para
  `admin`; concursos são comuns. `/usuarios`, o endereço da planilha e
  `/reset` exigem `admin`. O ADR 0004 diz por quê.
- HTML do servidor com HTMX (`Vary: HX-Request` quando a rota devolve página
  ou fragmento) é o padrão, não proibição: JSON ou JS novo pode entrar desde
  que não duplique regra que já vive no servidor.
- Sessão, CSRF, limite de login, senhas, cabeçalhos e CSP, formatação pt-BR e
  `/health` vêm do SharedAuth; `app/core/security.py` e
  `app/core/formatting.py` são adaptadores finos. A biblioteca vem do GitHub,
  na tag do `pyproject.toml` e no commit do `uv.lock`. Variação nasce aqui e,
  se servir aos outros, sobe para a biblioteca com tag nova.

## Armadilhas

- O dump de produção do bloco comum se confere com
  `python cli.py listar --projeto mega_sena_vps`, na pasta do BackupRestore;
  `backup --projeto mega_sena` copia só o banco local de testes.
- `.secrets/` (criado por `scripts/provision_secrets.ps1`; `-Force` é rotação
  coordenada) e `.certs/` vivem só onde rodam: um reclone no VPS
  (`/home/ubuntu/apps/mega-sena`) precisa restaurá-los, ou o build falha. Os
  dados ficam no volume `mega-sena_postgres_data`, fora da pasta do código.
- A CI roda o Trivy como contêiner, com `docker save` e `--input`: action de
  terceiro é barrada pela política do repositório (`startup_failure` sem log),
  e montar o socket Docker daria root ao scanner. Por isso o serviço servido
  mantém `image:` com nome fixo.
- Vulnerabilidade sem correção publicada: `--ignore-vuln <ID>` no `pip-audit`,
  com comentário e data. O Trivy já ignora o que não tem correção.
