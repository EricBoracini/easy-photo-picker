"""Read photo metadata without modifying the source file."""

import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
from datetime import datetime

from PIL import ExifTags, Image


EXIFTOOL_PATH = Path(__file__).parent / "vendor" / "exiftool" / "exiftool.exe"
CATEGORIES = ("Resumo", "Arquivo", "Câmera", "Exposição", "Lente", "GPS", "IPTC/XMP", "Todos")

FIELDS = {
    "Resumo": {
        "DateTimeOriginal": "Data da captura",
        "CreateDate": "Data de criação",
        "SubSecDateTimeOriginal": "Data da captura com fuso e frações",
        "ImageSize": "Dimensões",
        "Rating": "Avaliação",
    },
    "Arquivo": {
        "FileType": "Formato",
        "MIMEType": "Tipo MIME",
        "ImageWidth": "Largura",
        "ImageHeight": "Altura",
        "Orientation": "Orientação",
        "BitsPerSample": "Bits por amostra",
        "BitDepth": "Profundidade de bits",
        "Compression": "Compressão",
        "ColorSpace": "Espaço de cor",
        "ProfileDescription": "Perfil de cor",
        "DNGVersion": "Versão DNG",
    },
    "Câmera": {
        "Make": "Fabricante",
        "Model": "Modelo",
        "CameraModelName": "Modelo da câmera",
        "UniqueCameraModel": "Modelo da câmera",
        "BodySerialNumber": "Número de série",
        "SerialNumber": "Número de série",
        "Software": "Software",
        "FirmwareVersion": "Versão do firmware",
        "ShutterCount": "Contagem de disparos",
    },
    "Exposição": {
        "ExposureTime": "Tempo de exposição",
        "ShutterSpeed": "Velocidade do obturador",
        "FNumber": "Abertura",
        "ISO": "ISO",
        "ISOSpeedRatings": "ISO",
        "PhotographicSensitivity": "ISO",
        "ExposureCompensation": "Compensação de exposição",
        "ExposureBiasValue": "Compensação de exposição",
        "ExposureProgram": "Programa de exposição",
        "ExposureMode": "Modo de exposição",
        "MeteringMode": "Modo de medição",
        "Flash": "Flash",
        "WhiteBalance": "Balanço de branco",
    },
    "Lente": {
        "LensMake": "Fabricante da lente",
        "LensModel": "Modelo da lente",
        "Lens": "Lente",
        "LensID": "Identificação da lente",
        "LensType": "Tipo de lente",
        "LensSerialNumber": "Número de série da lente",
        "LensInfo": "Especificações da lente",
        "LensSpecification": "Especificações da lente",
        "FocalLength": "Distância focal",
        "FocalLengthIn35mmFormat": "Distância focal equivalente em 35 mm",
        "FocalLengthIn35mmFilm": "Distância focal equivalente em 35 mm",
        "MaxApertureValue": "Abertura máxima",
    },
    "GPS": {
        "GPSPosition": "Coordenadas",
        "GPSLatitude": "Latitude",
        "GPSLatitudeRef": "Referência da latitude",
        "GPSLongitude": "Longitude",
        "GPSLongitudeRef": "Referência da longitude",
        "GPSAltitude": "Altitude",
        "GPSAltitudeRef": "Referência da altitude",
        "GPSDateTime": "Data e hora GPS",
        "GPSDateStamp": "Data GPS",
        "GPSTimeStamp": "Hora GPS",
        "GPSImgDirection": "Direção da câmera",
        "GPSMapDatum": "Referencial geodésico",
        "GPSHPositioningError": "Erro horizontal",
    },
    "IPTC/XMP": {
        "Title": "Título",
        "ObjectName": "Título",
        "Headline": "Manchete",
        "Description": "Descrição",
        "Caption-Abstract": "Legenda",
        "Creator": "Autor",
        "By-line": "Autor",
        "Artist": "Autor",
        "Credit": "Crédito",
        "Copyright": "Direitos autorais",
        "CopyrightNotice": "Direitos autorais",
        "Rights": "Direitos autorais",
        "Keywords": "Palavras-chave",
        "Subject": "Palavras-chave",
        "City": "Cidade",
        "Location": "Local",
        "Country": "País",
        "Country-PrimaryLocationName": "País",
        "Rating": "Avaliação",
        "Label": "Etiqueta",
    },
}

BINARY_SUMMARY = re.compile(r"^\(Binary data (\d+) bytes?(?:,.*)?\)$", re.DOTALL)


def _display(value):
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"Dados binários ({len(value)} bytes)"
    if isinstance(value, str):
        summary = BINARY_SUMMARY.fullmatch(value)
        return f"Dados binários ({summary[1]} bytes)" if summary else value
    if isinstance(value, dict):
        return {str(key): _display(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_display(item) for item in value]
    if value is None or isinstance(value, (int, float, bool)):
        return value
    return str(value)


def _format(value):
    value = _display(value)
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _read_exiftool(path):
    command = [
        str(EXIFTOOL_PATH), "-config", "", "-j", "-G1:4", "-a", "-s", "-struct",
        "-U", "-charset", "filename=UTF8", "-@", "-",
    ]
    completed = subprocess.run(
        command, input=(str(path) + "\n").encode("utf-8"), capture_output=True,
        timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        shell=False, check=False, env={**os.environ, "LC_ALL": "C"},
    )
    records = json.loads(completed.stdout.decode("utf-8-sig"))
    if not isinstance(records, list) or len(records) != 1 or not isinstance(records[0], dict):
        raise ValueError("Resposta inesperada do ExifTool")
    tags = records[0]
    failed = completed.returncode != 0 or any(
        key.rsplit(":", 1)[-1] == "Error" for key in tags
    )
    warnings = [
        _format(value) for key, value in tags.items()
        if key.rsplit(":", 1)[-1] in {"Warning", "Error"}
    ]
    if not warnings and completed.stderr.strip():
        warnings.append(completed.stderr.decode("utf-8", errors="replace").strip())
    return tags, failed, warnings


def _read_pillow(path, tags):
    with Image.open(path) as image:
        tags["Pillow:FileType"] = image.format
        tags["Pillow:ImageWidth"], tags["Pillow:ImageHeight"] = image.size
        tags["Pillow:ImageSize"] = f"{image.width} × {image.height}"
        exif = image.getexif()
        for group, ifd, names in (
            ("IFD0", None, ExifTags.TAGS),
            ("ExifIFD", ExifTags.IFD.Exif, ExifTags.TAGS),
            ("GPS", ExifTags.IFD.GPSInfo, ExifTags.GPSTAGS),
            ("InteropIFD", ExifTags.IFD.Interop, ExifTags.TAGS),
            ("IFD1", ExifTags.IFD.IFD1, ExifTags.TAGS),
        ):
            directory = exif if ifd is None else exif.get_ifd(ifd)
            for number, value in directory.items():
                tags[f"{group}:{names.get(number, f'Tag0x{number:04X}')}"] = value


def _add_tags(result, tags):
    for key, raw_value in tags.items():
        value = _format(raw_value)
        group, _, tag = key.rpartition(":")
        result["Todos"].append((key if group else f"ExifTool:{key}", value))
        namespace = group.split(":", 1)[0]
        for category, labels in FIELDS.items():
            label = labels.get(tag)
            if label and raw_value is not None and value.strip():
                row = (label, value)
                if row not in result[category]:
                    result[category].append(row)
        if namespace == "GPS" and tag not in FIELDS["GPS"]:
            result["GPS"].append((tag, value))


def read_metadata(path: str | os.PathLike[str]) -> dict[str, list[tuple[str, str]]]:
    """Return the eight display categories, with namespaced raw tags in Todos."""
    result = {category: [] for category in CATEGORIES}
    summary = result["Resumo"]
    photo = Path(path).absolute()
    result["Arquivo"].extend([
        ("Nome", photo.name), ("Caminho", str(photo)), ("Extensão", photo.suffix),
    ])
    try:
        info = photo.stat()
        if not stat.S_ISREG(info.st_mode):
            raise OSError("O caminho não é um arquivo")
    except (OSError, ValueError):
        summary.append(("Status", "Arquivo indisponível para leitura de metadados."))
        return result
    result["Arquivo"].extend([
        ("Tamanho", f"{info.st_size} bytes"),
        ("Modificado em", datetime.fromtimestamp(info.st_mtime).astimezone().isoformat(
            sep=" ", timespec="seconds"
        )),
    ])

    tags = {}
    fallback_reason = "ExifTool não encontrado."
    try:
        if any(character in str(photo) for character in "\r\n\0"):
            fallback_reason = "O caminho contém caracteres incompatíveis com o ExifTool."
        elif EXIFTOOL_PATH.is_file():
            tags, failed, warnings = _read_exiftool(photo)
            summary.extend(("Aviso", warning) for warning in warnings)
            if not failed:
                summary.append(("Fonte", "ExifTool"))
                _add_tags(result, tags)
                return result
            fallback_reason = "ExifTool retornou um erro."
    except subprocess.TimeoutExpired:
        fallback_reason = "ExifTool excedeu o limite de 20 segundos."
    except (OSError, ValueError):
        fallback_reason = "Não foi possível executar ou interpretar a saída do ExifTool."

    summary.append(("Aviso", fallback_reason))
    fallback = {}
    try:
        _read_pillow(photo, fallback)
        summary.append(("Fonte", "Pillow (leitura parcial de metadados)"))
    except (
        OSError, ValueError, SyntaxError, TypeError, EOFError, struct.error,
        Image.DecompressionBombError,
    ):
        summary.append(("Status", "Pillow não conseguiu concluir a leitura de metadados."))
    for key, value in fallback.items():
        tags.setdefault(key, value)
    _add_tags(result, tags)
    return result
