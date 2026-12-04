"""Распаковка архивов от банков: .zip и .7z (Halyk присылает реестр в .7z).

Из архива берутся только файлы выписок (Excel, CSV, PDF); вложенные архивы тоже раскрываются.
Если архив под паролем — пробуются пароли из настройки «archive_passwords» (по одному в строке).
"""
import io
import os
import tempfile
import zipfile

from . import db

ARCHIVE_EXT = (".zip", ".7z")
STATEMENT_EXT = (".xlsx", ".xls", ".xlsm", ".csv", ".pdf", ".xml")
MAX_FILES = 50
MAX_SIZE = 100 * 1024 * 1024        # защита от «архивных бомб»


class ArchiveError(Exception):
    pass


def is_archive(name: str) -> bool:
    return (name or "").lower().endswith(ARCHIVE_EXT)


def _passwords() -> list[str]:
    return [p.strip() for p in (db.get_setting("archive_passwords") or "").splitlines() if p.strip()]


def _zip_name(info: zipfile.ZipInfo) -> str:
    # архиваторы Windows пишут русские имена в cp866 без флага UTF-8
    if info.flag_bits & 0x800:
        return info.filename
    try:
        return info.filename.encode("cp437").decode("cp866")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return info.filename


def _from_zip(data: bytes) -> list[tuple[str, bytes]]:
    out = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        if sum(i.file_size for i in infos) > MAX_SIZE:
            raise ArchiveError("Архив слишком большой")
        for i in infos[:MAX_FILES]:
            if i.flag_bits & 0x1:                          # зашифрован
                for pwd in _passwords():
                    try:
                        out.append((_zip_name(i), z.read(i, pwd=pwd.encode())))
                        break
                    except RuntimeError:
                        continue
                else:
                    raise ArchiveError("Архив защищён паролем. Укажите пароль в «Настройки» → «Пароли архивов».")
            else:
                out.append((_zip_name(i), z.read(i)))
    return out


def _from_7z(data: bytes) -> list[tuple[str, bytes]]:
    import py7zr

    last = None
    for pwd in [None] + _passwords():
        try:
            with py7zr.SevenZipFile(io.BytesIO(data), password=pwd) as z:
                if z.needs_password() and pwd is None:
                    continue
                infos = [i for i in z.list() if not i.is_directory]
                if sum(i.uncompressed or 0 for i in infos) > MAX_SIZE:
                    raise ArchiveError("Архив слишком большой")
                with tempfile.TemporaryDirectory() as tmp:
                    z.extractall(path=tmp)
                    out = []
                    for root, _, names in os.walk(tmp):
                        for n in names:
                            with open(os.path.join(root, n), "rb") as f:
                                out.append((n, f.read()))
                    return out[:MAX_FILES]
        except ArchiveError:
            raise
        except Exception as e:  # noqa: BLE001 — неверный пароль/повреждённый архив
            last = e
    if last is None or "password" in str(last).lower():
        raise ArchiveError("Архив защищён паролем. Укажите пароль в «Настройки» → «Пароли архивов».")
    raise ArchiveError(f"Не удалось распаковать архив: {last}")


def extract(name: str, data: bytes, depth: int = 0) -> list[tuple[str, bytes]]:
    """Файлы выписок из архива: [(имя файла, содержимое)]."""
    # формат — по содержимому, а не по расширению: Halyk присылает zip с именем «.7z»
    if data[:6] == b"7z\xbc\xaf\x27\x1c":
        kind = "7z"
    elif data[:2] == b"PK":
        kind = "zip"
    else:
        raise ArchiveError("Архив повреждён или это не zip/7z")
    try:
        items = _from_7z(data) if kind == "7z" else _from_zip(data)
    except (zipfile.BadZipFile, OSError) as e:
        raise ArchiveError(f"Архив повреждён: {e}") from e
    out = []
    for n, b in items:
        base = os.path.basename(n.replace("\\", "/"))
        if is_archive(base) and depth < 2:
            out += extract(base, b, depth + 1)
        elif base.lower().endswith(STATEMENT_EXT):
            out.append((base, b))
    return out
