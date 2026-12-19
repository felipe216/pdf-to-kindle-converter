"""Command-line interface for pdf-to-kindle-converter."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from pdf_to_kindle.pipeline import EngineChoice, convert_pdf_to_epub

app = typer.Typer(
    name="pdf2kindle",
    help="Converte PDFs digitais de teologia e história em EPUB 3 100% nativo para Kindle.",
    no_args_is_help=True,
)
console = Console()


@app.command()
def convert(
    pdf: Annotated[Path, typer.Argument(help="Caminho do arquivo PDF digital de entrada.")],
    output: Annotated[
        Path | None,
        typer.Option("-o", "--output", help="Caminho do EPUB 3 de saída."),
    ] = None,
    engine: Annotated[
        EngineChoice,
        typer.Option(
            "--engine",
            help=(
                "Motor de extração: 'docling' (layout neural na GPU + texto nativo) "
                "ou 'fast' (PyMuPDF geométrico)."
            ),
        ),
    ] = "docling",
    device: Annotated[
        str,
        typer.Option("--device", help="Dispositivo para o Docling: auto, cuda ou cpu."),
    ] = "auto",
    title: Annotated[str | None, typer.Option("--title", help="Título do livro.")] = None,
    author: Annotated[str | None, typer.Option("--author", help="Autor do livro.")] = None,
    lang: Annotated[str, typer.Option("--lang", help="Código BCP-47 do idioma.")] = "pt-BR",
    no_cover: Annotated[
        bool,
        typer.Option("--no-cover", help="Não extrair a página 1 como capa."),
    ] = False,
    audit_json: Annotated[
        Path | None,
        typer.Option("--audit-json", help="Salvar relatório detalhado de auditoria em JSON."),
    ] = None,
) -> None:
    """Converte um PDF digital para EPUB 3 com notas de rodapé em popup nativo do Kindle."""
    if not pdf.exists():
        console.print(f"[red]Erro:[/red] arquivo não encontrado: {pdf}")
        raise typer.Exit(code=1)

    with console.status(f"[bold cyan]Convertendo {pdf.name} (engine={engine})...[/bold cyan]"):
        out_path, report = convert_pdf_to_epub(
            pdf,
            output,
            engine=engine,
            device=device,
            title=title,
            author=author,
            language=lang,
            extract_cover=not no_cover,
        )

    table = Table(title="Relatório de Conversão — EPUB 3 Kindle")
    table.add_column("Métrica", style="cyan")
    table.add_column("Valor", style="bold")
    table.add_row("Arquivo gerado", str(out_path))
    table.add_row("Motor", report.engine)
    table.add_row("Páginas processadas", str(report.total_pages))
    table.add_row("Capítulos", str(report.chapters_count))
    table.add_row("Notas de rodapé encontradas", str(report.total_footnotes))
    table.add_row("Notas linkadas (popup Kindle)", str(report.linked_footnotes))
    table.add_row("Notas longas unidas entre páginas", str(report.stitched_multipage_footnotes))
    table.add_row("Notas órfãs", str(len(report.orphan_footnotes)))
    table.add_row("Referências sem nota", str(len(report.unlinked_references)))
    console.print(table)

    for warning in report.warnings:
        console.print(f"[yellow]Aviso:[/yellow] {warning}")

    if audit_json is not None:
        audit_json.parent.mkdir(parents=True, exist_ok=True)
        audit_json.write_text(report.model_dump_json(indent=2), encoding="utf-8")
        console.print(f"[green]Auditoria salva em:[/green] {audit_json}")

    console.print(
        "\n[bold green]Pronto![/bold green] Envie o arquivo [cyan].epub[/cyan] pelo "
        "[bold]Send to Kindle[/bold] (amazon.com.br/sendtokindle) para conversão nativa em KFX."
    )


@app.command()
def doctor() -> None:
    """Verifica ambiente local, GPU CUDA e dependências instaladas."""
    import pymupdf
    import torch

    table = Table(title="Diagnóstico do Ambiente")
    table.add_column("Componente", style="cyan")
    table.add_column("Status", style="bold")
    table.add_row("PyMuPDF", pymupdf.__doc__.splitlines()[0] if pymupdf.__doc__ else "OK")
    table.add_row("PyTorch", torch.__version__)

    if torch.cuda.is_available():
        gpu_name = torch.cuda.get_device_name(0)
        vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024**3)
        table.add_row("GPU CUDA", f"[green]{gpu_name} ({vram_gb:.1f} GB VRAM)[/green]")
    else:
        table.add_row("GPU CUDA", "[yellow]Indisponível (usará CPU)[/yellow]")

    try:
        import docling  # noqa: F401

        table.add_row("Docling (Layout Neural)", "[green]Instalado[/green]")
    except ImportError:
        table.add_row("Docling (Layout Neural)", "[red]Não instalado[/red]")

    console.print(table)
