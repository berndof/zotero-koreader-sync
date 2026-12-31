# zotero-koreader-sync

Sincronizador local sem dependências externas (Python 3 stdlib) entre:
- **Zotero** (`~/Zotero/zotero.sqlite`, sempre lido em cópia temporária `?mode=ro`)
- **KOReader** (`~/Books/**/*.sdr/metadata.*.lua`)
- **Notas Markdown / Obsidian** (`~/Notes/main/Livros/*.md`)

## Garantias de segurança
- Nunca altera `zotero.sqlite` nem `~/Zotero/storage/*`.
- Nunca altera nada fora de `<!-- BEGIN ZOTERO-KOREADER-SYNC --> ... <!-- END ZOTERO-KOREADER-SYNC -->`.
- Se não existir `.sdr` local em `~/Books` para um livro que já tem progresso/grifos do KOReader na nota, esses dados são preservados integralmente.
- Escrita atômica (`.tmp` + `os.replace`) apenas quando o conteúdo muda (100% idempotente).

## Uso
```bash
# Pré-visualizar mudanças sem gravar nada
zotero-koreader-sync --dry-run --verbose

# Executar sincronização (apenas itens ativos, com nota existente, .sdr ou anotações)
zotero-koreader-sync --verbose

# Incluir também todos os livros ainda intocados (⭐ New)
zotero-koreader-sync --all --verbose
```

## Testes
```bash
make test
```

## Syncthing / KOReader
A pasta `~/Books` está registrada no Syncthing com ID `books-koreader`.
Para parear com o leitor KOReader ou outro dispositivo, basta compartilhar a pasta `books-koreader` na UI do Syncthing (`http://127.0.0.1:8384`).
Os sidecars `*.sdr` **não** são ignorados pelo `.stignore` de `~/Books`.
