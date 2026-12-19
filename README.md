# pdf-to-kindle-converter

Conversor local acelerado por GPU de **PDFs digitais** (especialmente livros técnicos de teologia e história) para **EPUB 3 100% nativo no Kindle**.

## Principais Recursos

- **Zero alucinação de texto:** extrai a camada de texto digital nativa via `PyMuPDF`, preservando itálicos, negritos e sobrescritos.
- **Layout neural na GPU (Docling) + heurísticas geométricas:** classifica corpo, títulos, citações em bloco, cabeçalhos/rodapés correntes e notas de rodapé.
- **Notas de rodapé longas entre páginas:** máquina de estados que religa automaticamente notas que começam no rodapé de uma página e continuam na próxima.
- **Popups nativos no Kindle:** gera marcação EPUB 3 (`epub:type="noteref"` + `<aside epub:type="footnote">`) que o **Send to Kindle** converte em **KFX** com popups de nota ao tocar no número.
- **Relatório de auditoria:** informa quantas notas foram encontradas, linkadas, unidas entre páginas e se houve notas órfãs.

## Instalação (com `uv`)

```bash
uv sync
```

Verifique se sua GPU CUDA e o Docling estão prontos:

```bash
uv run pdf2kindle doctor
```

## Uso

### 1. Modo Padrão (Híbrido: Docling GPU + PyMuPDF)

```bash
uv run pdf2kindle convert meu-livro.pdf -o meu-livro.epub
```

### 2. Modo Rápido (100% PyMuPDF geométrico, sem carregar modelos neurais)

```bash
uv run pdf2kindle convert meu-livro.pdf --engine fast
```

### 3. Opções úteis

```bash
uv run pdf2kindle convert meu-livro.pdf \
  -o saida/meu-livro.epub \
  --title "História da Teologia Cristã" \
  --author "Roger Olson" \
  --lang pt-BR \
  --audit-json saida/relatorio.json
```

## Como deixar 100% nativo no Kindle

Envie o arquivo `.epub` gerado pelo **Send to Kindle** (`amazon.com.br/sendtokindle` ou app Kindle). A Amazon converte automaticamente o EPUB 3 para **KFX** (*Enhanced Typesetting*), habilitando:

- Ajuste livre de fonte, tamanho, margens, espaçamento e modo escuro;
- Hifenização e dicionário nativos;
- **Popups nativos de notas de rodapé** (sem sair da página atual);
- Sincronização Whispersync entre dispositivos.

## Desenvolvimento e Testes

```bash
uv run pytest -v
uv run ruff check .
```
