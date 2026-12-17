#!/usr/bin/env python3
"""
Organizador de arquivos: move os arquivos de uma pasta para subpastas
por categoria (Imagens, Documentos, Vídeos...), com base na extensão,
e encontra arquivos duplicados comparando o conteúdo (hash SHA-256).

Uso:
    python organizador.py ~/Downloads                         # organiza
    python organizador.py ~/Downloads --simular               # só mostra o que faria
    python organizador.py ~/Downloads --por-data              # subpastas ano/mês dentro de cada categoria
    python organizador.py ~/Downloads --duplicados            # lista arquivos duplicados (não move nada)
    python organizador.py ~/Downloads --duplicados --mover    # move as cópias extras para "Duplicados/"
    python organizador.py ~/Downloads --registrar             # salva o hash de todos os arquivos (linha de base)
    python organizador.py ~/Downloads --verificar             # compara com a linha de base: modificados/novos/removidos
    python organizador.py ~/Downloads --verificar --mover     # move os modificados para "Modificados/"
    python organizador.py ~/Downloads --registrar --base ~/seguro/downloads.json   # guarda os hashes em outro lugar
    python organizador.py ~/Downloads --verificar --base ~/seguro/downloads.json
    python organizador.py ~/Downloads --desfazer              # desfaz a última operação
"""

import argparse
import hashlib
import json
import shutil
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

CATEGORIAS = {
    "Imagens": {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".svg", ".heic", ".tiff", ".ico"},
    "Documentos": {".pdf", ".doc", ".docx", ".odt", ".txt", ".rtf", ".md", ".epub"},
    "Planilhas": {".xls", ".xlsx", ".ods", ".csv"},
    "Apresentacoes": {".ppt", ".pptx", ".odp"},
    "Videos": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".flv"},
    "Audios": {".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a"},
    "Compactados": {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz"},
    "Codigo": {".py", ".js", ".ts", ".html", ".css", ".java", ".c", ".cpp", ".h",
               ".go", ".rs", ".sh", ".json", ".xml", ".yml", ".yaml", ".sql"},
    "Executaveis": {".exe", ".msi", ".deb", ".rpm", ".appimage", ".apk", ".dmg"},
}
OUTROS = "Outros"
DUPLICADOS = "Duplicados"
MODIFICADOS = "Modificados"
LOG_NOME = ".organizador_log.json"
HASHES_NOME = ".organizador_hashes.json"
TAMANHO_BLOCO = 1024 * 1024  # lê 1 MB por vez, para não carregar arquivos grandes inteiros na memória


# ---------------------------------------------------------------- utilidades

def categoria_de(arquivo: Path) -> str:
    ext = arquivo.suffix.lower()
    for nome, extensoes in CATEGORIAS.items():
        if ext in extensoes:
            return nome
    return OUTROS


def destino_livre(destino: Path) -> Path:
    """Se já existir um arquivo com o mesmo nome, gera 'nome (1).ext', 'nome (2).ext'..."""
    if not destino.exists():
        return destino
    i = 1
    while True:
        candidato = destino.with_name(f"{destino.stem} ({i}){destino.suffix}")
        if not candidato.exists():
            return candidato
        i += 1


def ignorar(arquivo: Path) -> bool:
    return (arquivo.name == LOG_NOME
            or arquivo.name.startswith(".")
            or arquivo.resolve() == Path(__file__).resolve())


def ler_log(pasta: Path) -> list:
    """O log é uma pilha de operações; cada operação é uma lista de movimentos."""
    log = pasta / LOG_NOME
    if not log.exists():
        return []
    dados = json.loads(log.read_text(encoding="utf-8"))
    if dados and isinstance(dados[0], dict):  # formato antigo: uma única operação
        dados = [dados]
    return dados


def registrar_operacao(pasta: Path, movimentos: list) -> None:
    pilha = ler_log(pasta)
    pilha.append(movimentos)
    (pasta / LOG_NOME).write_text(json.dumps(pilha, indent=2, ensure_ascii=False), encoding="utf-8")


def mover(origem: Path, pasta_destino: Path, pasta: Path, simular: bool, movimentos: list) -> None:
    destino = destino_livre(pasta_destino / origem.name)
    print(f"{'[simulação] ' if simular else ''}{origem.relative_to(pasta)}  ->  {destino.relative_to(pasta)}")
    if not simular:
        pasta_destino.mkdir(parents=True, exist_ok=True)
        shutil.move(str(origem), str(destino))
        movimentos.append({"de": str(origem), "para": str(destino)})


# ---------------------------------------------------------------- organizar

def organizar(pasta: Path, simular: bool, por_data: bool) -> None:
    movimentos = []

    for arquivo in sorted(pasta.iterdir()):
        if not arquivo.is_file() or ignorar(arquivo):
            continue

        pasta_destino = pasta / categoria_de(arquivo)
        if por_data:
            data = datetime.fromtimestamp(arquivo.stat().st_mtime)
            pasta_destino = pasta_destino / f"{data:%Y}" / f"{data:%m}"
        mover(arquivo, pasta_destino, pasta, simular, movimentos)

    if simular:
        return
    if not movimentos:
        print("Nada para organizar.")
        return
    registrar_operacao(pasta, movimentos)
    print(f"\n{len(movimentos)} arquivo(s) organizados. Use --desfazer para reverter.")


# ---------------------------------------------------------------- duplicados

def hash_arquivo(arquivo: Path) -> str:
    h = hashlib.sha256()
    with arquivo.open("rb") as f:
        while bloco := f.read(TAMANHO_BLOCO):
            h.update(bloco)
    return h.hexdigest()


def listar_arquivos(pasta: Path):
    """Todos os arquivos da pasta e subpastas, exceto ocultos e as pastas de quarentena."""
    for arquivo in pasta.rglob("*"):
        if not arquivo.is_file() or arquivo.is_symlink() or ignorar(arquivo):
            continue
        rel = arquivo.relative_to(pasta)
        if rel.parts[0] in (DUPLICADOS, MODIFICADOS) or any(p.startswith(".") for p in rel.parts):
            continue
        yield arquivo


def encontrar_duplicados(pasta: Path) -> list[list[Path]]:
    """Retorna grupos de arquivos com conteúdo idêntico (procura em subpastas também).

    1º agrupa por tamanho (rápido); só calcula hash de arquivos com o mesmo tamanho,
    já que arquivos de tamanhos diferentes nunca podem ser iguais.
    """
    por_tamanho = defaultdict(list)
    for arquivo in listar_arquivos(pasta):
        por_tamanho[arquivo.stat().st_size].append(arquivo)

    por_hash = defaultdict(list)
    for tamanho, arquivos in por_tamanho.items():
        if len(arquivos) < 2 or tamanho == 0:
            continue  # tamanho único = sem duplicata; arquivos vazios são ignorados
        for arquivo in arquivos:
            try:
                por_hash[hash_arquivo(arquivo)].append(arquivo)
            except OSError as e:
                print(f"Aviso: não foi possível ler {arquivo}: {e}")

    grupos = []
    for arquivos in por_hash.values():
        if len(arquivos) > 1:
            # o "original" é o arquivo mais antigo; em empate, o de caminho mais curto
            arquivos.sort(key=lambda p: (p.stat().st_mtime, len(p.parts), str(p)))
            grupos.append(arquivos)
    return sorted(grupos, key=lambda g: str(g[0]))


def formatar_tamanho(n: int) -> str:
    for unidade in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unidade}" if unidade == "B" else f"{n:.1f} {unidade}"
        n /= 1024
    return f"{n:.1f} TB"


def duplicados(pasta: Path, mover_extras: bool, simular: bool) -> None:
    grupos = encontrar_duplicados(pasta)
    if not grupos:
        print("Nenhum arquivo duplicado encontrado.")
        return

    desperdicado = 0
    for i, grupo in enumerate(grupos, 1):
        tamanho = grupo[0].stat().st_size
        desperdicado += tamanho * (len(grupo) - 1)
        print(f"Grupo {i} ({formatar_tamanho(tamanho)} cada):")
        print(f"   original: {grupo[0].relative_to(pasta)}")
        for copia in grupo[1:]:
            print(f"   cópia:    {copia.relative_to(pasta)}")

    total_copias = sum(len(g) - 1 for g in grupos)
    print(f"\n{total_copias} cópia(s) em {len(grupos)} grupo(s), "
          f"ocupando {formatar_tamanho(desperdicado)} à toa.")

    if not mover_extras:
        print("Use --duplicados --mover para mover as cópias para a pasta 'Duplicados'.")
        return

    print()
    movimentos = []
    for grupo in grupos:
        for copia in grupo[1:]:
            # mantém a estrutura de subpastas dentro de Duplicados/ para saber de onde veio
            mover(copia, pasta / DUPLICADOS / copia.parent.relative_to(pasta), pasta, simular, movimentos)

    if movimentos:
        registrar_operacao(pasta, movimentos)
        print(f"\n{len(movimentos)} cópia(s) movidas para '{DUPLICADOS}/'. "
              "Confira e apague a pasta quando quiser. Use --desfazer para reverter.")


# ---------------------------------------------------------------- integridade

def arquivos_monitorados(pasta: Path, base: Path):
    """Arquivos a monitorar, sem incluir o próprio arquivo de linha de base se ele estiver na pasta."""
    for arquivo in listar_arquivos(pasta):
        if arquivo.resolve() != base:
            yield arquivo


def registrar(pasta: Path, base: Path) -> None:
    """Salva o hash de cada arquivo como linha de base para comparações futuras."""
    hashes = {}
    for arquivo in sorted(arquivos_monitorados(pasta, base)):
        try:
            st = arquivo.stat()
            hashes[arquivo.relative_to(pasta).as_posix()] = {
                "sha256": hash_arquivo(arquivo),
                "tamanho": st.st_size,
                "modificado_em": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
            }
        except OSError as e:
            print(f"Aviso: não foi possível ler {arquivo}: {e}")

    dados = {
        "pasta": str(pasta),
        "registrado_em": datetime.now().isoformat(timespec="seconds"),
        "arquivos": hashes,
    }
    base.parent.mkdir(parents=True, exist_ok=True)
    base.write_text(json.dumps(dados, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Linha de base salva: {len(hashes)} arquivo(s) registrados em {base}")
    if base.is_relative_to(pasta):
        print("Dica: a linha de base está dentro da pasta monitorada. Para mais segurança, "
              "use --base apontando para um local fora dela.")
    print("Depois use --verificar (com o mesmo --base) para ver o que mudou.")


def verificar(pasta: Path, arquivo_hashes: Path, mover_modificados: bool, simular: bool) -> None:
    if not arquivo_hashes.exists():
        sys.exit(f"Nenhuma linha de base encontrada em {arquivo_hashes}. Rode primeiro com --registrar.")
    try:
        base = json.loads(arquivo_hashes.read_text(encoding="utf-8"))
        antigos = {caminho: info["sha256"] for caminho, info in base["arquivos"].items()}
    except (json.JSONDecodeError, KeyError, TypeError, AttributeError):
        sys.exit(f"Erro: {arquivo_hashes} não é uma linha de base válida (arquivo corrompido ou alterado?).")

    pasta_registrada = base.get("pasta")
    if pasta_registrada and Path(pasta_registrada) != pasta:
        sys.exit(f"Erro: esta linha de base foi registrada para '{pasta_registrada}', não para '{pasta}'.")

    atuais = {}
    for arquivo in arquivos_monitorados(pasta, arquivo_hashes):
        try:
            atuais[arquivo.relative_to(pasta).as_posix()] = hash_arquivo(arquivo)
        except OSError as e:
            print(f"Aviso: não foi possível ler {arquivo}: {e}")

    modificados = sorted(c for c in atuais.keys() & antigos.keys() if atuais[c] != antigos[c])
    novos = set(atuais.keys() - antigos.keys())
    removidos = set(antigos.keys() - atuais.keys())

    # um arquivo "removido" cujo hash aparece num "novo" foi só movido/renomeado, não alterado
    novos_por_hash = defaultdict(list)
    for c in novos:
        novos_por_hash[atuais[c]].append(c)
    movidos = []
    for c in sorted(removidos):
        candidatos = novos_por_hash.get(antigos[c])
        if candidatos:
            destino = candidatos.pop(0)
            movidos.append((c, destino))
            removidos.discard(c)
            novos.discard(destino)

    print(f"Linha de base de {base['registrado_em']}\n")
    secoes = [
        ("MODIFICADOS (conteúdo alterado)", [f"{c}\n      antes: {antigos[c]}\n      agora: {atuais[c]}"
                                             for c in modificados]),
        ("MOVIDOS/RENOMEADOS (mesmo conteúdo)", [f"{a}  ->  {b}" for a, b in movidos]),
        ("NOVOS", sorted(novos)),
        ("REMOVIDOS", sorted(removidos)),
    ]
    for titulo, itens in secoes:
        if itens:
            print(f"{titulo}: {len(itens)}")
            for item in itens:
                print(f"   {item}")
            print()

    if not (modificados or movidos or novos or removidos):
        print("Nenhuma alteração: todos os arquivos estão íntegros.")
        return

    if not modificados:
        return
    if not mover_modificados:
        print("Use --verificar --mover para mover os modificados para a pasta 'Modificados'.")
        return

    carimbo = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    pasta_lote = pasta / MODIFICADOS / carimbo
    movimentos = []
    for c in modificados:
        origem = pasta / c
        mover(origem, pasta_lote / origem.parent.relative_to(pasta), pasta, simular, movimentos)

    if simular or not movimentos:
        return
    relatorio = {
        "linha_de_base": base["registrado_em"],
        "verificado_em": carimbo,
        "arquivos": [{"caminho_original": c, "sha256_antes": antigos[c], "sha256_agora": atuais[c]}
                     for c in modificados],
    }
    (pasta_lote / "relatorio.json").write_text(json.dumps(relatorio, indent=2, ensure_ascii=False),
                                               encoding="utf-8")
    movimentos.append({"relatorio": str(pasta_lote / "relatorio.json")})
    registrar_operacao(pasta, movimentos)
    print(f"\n{len(modificados)} arquivo(s) modificado(s) movidos para '{pasta_lote.relative_to(pasta)}/' "
          "(com relatorio.json). Use --desfazer para reverter.")


# ---------------------------------------------------------------- desfazer

def desfazer(pasta: Path) -> None:
    pilha = ler_log(pasta)
    if not pilha:
        print("Nenhuma operação anterior encontrada para desfazer.")
        return

    movimentos = pilha.pop()
    for m in reversed(movimentos):
        if "relatorio" in m:
            Path(m["relatorio"]).unlink(missing_ok=True)
            continue
        atual, original = Path(m["para"]), Path(m["de"])
        if not atual.exists():
            print(f"Ignorado (não encontrado): {atual}")
            continue
        original.parent.mkdir(parents=True, exist_ok=True)
        destino = destino_livre(original)
        shutil.move(str(atual), str(destino))
        print(f"{atual.relative_to(pasta)}  ->  {destino.relative_to(pasta)}")

    # remove só as pastas criadas pelo organizador que ficaram vazias
    for nome in list(CATEGORIAS) + [OUTROS, DUPLICADOS, MODIFICADOS]:
        raiz = pasta / nome
        if not raiz.is_dir():
            continue
        for sub in sorted([raiz, *raiz.rglob("*")], key=lambda p: len(p.parts), reverse=True):
            if sub.is_dir() and not any(sub.iterdir()):
                sub.rmdir()

    log = pasta / LOG_NOME
    if pilha:
        log.write_text(json.dumps(pilha, indent=2, ensure_ascii=False), encoding="utf-8")
    else:
        log.unlink()
    print(f"\nOperação desfeita. ({len(pilha)} operação(ões) anterior(es) ainda podem ser desfeitas.)")


# ---------------------------------------------------------------- main

def main() -> None:
    p = argparse.ArgumentParser(description="Organiza arquivos de uma pasta por tipo e encontra duplicados.")
    p.add_argument("pasta", nargs="?", default=".", help="pasta a organizar (padrão: pasta atual)")
    p.add_argument("--simular", action="store_true", help="mostra o que seria feito, sem mover nada")
    p.add_argument("--por-data", action="store_true", help="separa também por ano/mês de modificação")
    p.add_argument("--duplicados", action="store_true", help="procura arquivos com conteúdo idêntico (SHA-256)")
    p.add_argument("--registrar", action="store_true", help="salva o hash de todos os arquivos (linha de base)")
    p.add_argument("--verificar", action="store_true", help="compara os hashes atuais com a linha de base")
    p.add_argument("--base", metavar="ARQUIVO",
                   help=f"com --registrar/--verificar: onde guardar/ler os hashes "
                        f"(padrão: <pasta>/{HASHES_NOME})")
    p.add_argument("--mover", action="store_true",
                   help="com --duplicados: move as cópias para 'Duplicados/'; "
                        "com --verificar: move os modificados para 'Modificados/'")
    p.add_argument("--desfazer", action="store_true", help="desfaz a última operação")
    args = p.parse_args()

    pasta = Path(args.pasta).expanduser().resolve()
    if not pasta.is_dir():
        sys.exit(f"Erro: '{pasta}' não é uma pasta.")
    if args.mover and not (args.duplicados or args.verificar):
        sys.exit("Erro: --mover só funciona junto com --duplicados ou --verificar.")
    if args.base and not (args.registrar or args.verificar):
        sys.exit("Erro: --base só funciona junto com --registrar ou --verificar.")

    base = Path(args.base).expanduser().resolve() if args.base else pasta / HASHES_NOME
    if base.is_dir():
        base = base / HASHES_NOME  # se passar uma pasta, usa o nome padrão dentro dela

    if args.desfazer:
        desfazer(pasta)
    elif args.registrar:
        registrar(pasta, base)
    elif args.verificar:
        verificar(pasta, base, args.mover, args.simular)
    elif args.duplicados:
        duplicados(pasta, args.mover, args.simular)
    else:
        organizar(pasta, args.simular, args.por_data)


if __name__ == "__main__":
    main()
