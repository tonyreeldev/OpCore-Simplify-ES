"""OpenCanopy themes for the boot picker, from chris1111's gallery.

The gallery has no license, so themes are downloaded from the author's release instead of being included here.
"""
import os
import plistlib
import posixpath
import re
import shutil
import urllib.parse
import zipfile

from Scripts import integrity_checker

GALLERY = "https://chris1111.github.io/My-Simple-OC-Themes/"
REPO = "https://github.com/chris1111/My-Simple-OC-Themes/"
DOWNLOADS = REPO + "releases/download/Archive_New-Themes/"
IMAGES = REPO + "raw/master/View%20Boot%200.7/"
OTHER_IMAGES = "https://user-images.githubusercontent.com/"
DEFAULT = {"name": "Flavours-MyDisk", "file": "Flavours-MyDisk.zip", "image": IMAGES + "Flavours-MyDisk.png"}
SHA256 = {"Flavours-MyDisk.zip": "0bb8649d9cf02b1754ed250d812ca9e72ed3817b03612e234295f33006d76f49"}
FOLDERS = ("Resources/Image/", "Resources/Font/", "Resources/Label/")
EXTENSIONS = (".icns", ".png", ".bin", ".lbl", ".l2x")
MAX_SIZE = 64 * 1024 ** 2
USE_FLAVOUR_ICON = 0x80  # OC_ATTR_USE_FLAVOUR_ICON: a different icon for each system
BACKUP = "config-antes-del-tema.plist"


class ThemeError(RuntimeError):
    pass


def parse_gallery(page):
    """[{name, file, image}] from the theme list inside the gallery's page."""
    themes = []
    for name, file, image in re.findall(r'\{name:"([^"]+)",url:"([^"]+)",img:"([^"]+)"', page or ""):
        if not re.fullmatch(r"[\w.-]+\.zip", file):
            continue
        if not image.startswith(OTHER_IMAGES):
            if ":" in image or "/" in image:
                continue
            image = IMAGES + urllib.parse.quote(image)
        themes.append({"name": name, "file": file, "image": image})
    return themes


def gallery(fetcher):
    themes = parse_gallery(fetcher.fetch_and_parse_content(GALLERY))
    if not themes:
        raise ThemeError("No se pudo leer la galería de temas. Revisa la conexión a internet.")
    return themes


def _members(archive):
    """({path inside OC: member}, PickerVariant) with only the theme's images, fonts and labels."""
    members = {}
    for member in archive.infolist():
        path = member.filename
        if member.is_dir() or not path.startswith(FOLDERS) or not path.lower().endswith(EXTENSIONS):
            continue
        if posixpath.normpath(path) != path or "\\" in path or ":" in path:
            raise ThemeError("El tema trae una ruta no admitida.")
        members[path] = member
    folders = [posixpath.dirname(path) for path in members if posixpath.basename(path) == "Cursor.icns"]
    if not folders or sum(member.file_size for member in members.values()) > MAX_SIZE:
        raise ThemeError("El archivo descargado no es un tema de OpenCore.")
    return members, min(folders, key=len)[len("Resources/Image/"):].replace("/", "\\")


def install(fetcher, theme, cache_dir, oc_dir, boot):
    """Adds a theme to an EFI/OC folder and selects it in config.plist's Misc > Boot."""
    package = os.path.join(cache_dir, theme["file"])
    expected = SHA256.get(theme["file"])
    try:
        cached = os.path.isfile(package) and (integrity_checker.IntegrityChecker().get_sha256(package) == expected if expected
                                              else zipfile.is_zipfile(package))
        if not cached:
            os.makedirs(cache_dir, exist_ok=True)
            if not fetcher.download_and_save_file(DOWNLOADS + urllib.parse.quote(theme["file"]), package, expected):
                raise ThemeError("No se pudo descargar el tema {}.".format(theme["name"]))
        with zipfile.ZipFile(package) as archive:
            members, variant = _members(archive)
            for path, member in members.items():
                target = os.path.join(oc_dir, *path.split("/"))
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with archive.open(member) as source, open(target, "wb") as out:
                    shutil.copyfileobj(source, out)
    except zipfile.BadZipFile:
        if os.path.exists(package):
            os.remove(package)
        raise ThemeError("El tema {} llegó dañado. Vuelve a intentarlo.".format(theme["name"]))
    except OSError as error:
        raise ThemeError("No se pudo copiar el tema: {}".format(error))
    boot["PickerMode"] = "External"
    boot["PickerVariant"] = variant
    boot["PickerAttributes"] = boot.get("PickerAttributes", 0) | USE_FLAVOUR_ICON


def install_or_keep(fetcher, theme, cache_dir, oc_dir, boot):
    """For a new EFI: a theme is only decoration, so without it OpenCore's own stays. Returns whether it was applied."""
    try:
        install(fetcher, theme, cache_dir, oc_dir, boot)
        return True
    except ThemeError as error:
        print("{} Se usará el tema de OpenCore.".format(error))
        return False


def find_oc(folder):
    """The OC folder inside an EFI, a USB drive or any of the folders in between."""
    for path in (folder, os.path.join(folder, "OC"), os.path.join(folder, "EFI", "OC")):
        if os.path.isfile(os.path.join(path, "config.plist")) and os.path.isfile(os.path.join(path, "OpenCore.efi")):
            return path
    raise ThemeError("Esa carpeta no tiene una EFI de OpenCore. Elige la carpeta EFI o la unidad que la contiene.")


def change(fetcher, theme, cache_dir, folder):
    """Changes the theme of an existing EFI. Only touches the theme's files and three keys of config.plist."""
    oc_dir = find_oc(folder)
    if os.path.exists(os.path.join(oc_dir, "vault.plist")):
        raise ThemeError("Esta EFI está protegida con Vault: cambiarla impediría arrancar.")
    config_path = os.path.join(oc_dir, "config.plist")
    with open(config_path, "rb") as f:
        original = f.read()
    try:
        config = plistlib.loads(original)
        boot = config["Misc"]["Boot"]
        drivers = {d["Path"] for d in config["UEFI"]["Drivers"] if d.get("Enabled")}
    except (ValueError, KeyError, TypeError, plistlib.InvalidFileException):
        raise ThemeError("El config.plist de esa EFI no se puede leer.")
    if "OpenCanopy.efi" not in drivers or not os.path.isfile(os.path.join(oc_dir, "Drivers", "OpenCanopy.efi")):
        raise ThemeError("Esta EFI no usa OpenCanopy, el menú gráfico que necesitan los temas.")
    previous = str(boot.get("PickerVariant", ""))
    install(fetcher, theme, cache_dir, oc_dir, boot)
    try:
        backup = os.path.join(oc_dir, BACKUP)
        if not os.path.exists(backup):
            with open(backup, "wb") as f:
                f.write(original)
        with open(config_path + ".tmp", "wb") as f:
            f.write(plistlib.dumps(config, sort_keys=False))
            f.flush()
            os.fsync(f.fileno())
        os.replace(config_path + ".tmp", config_path)
    except OSError as error:
        raise ThemeError("No se pudo guardar config.plist: {}".format(error))
    # The theme it had before, if it was also one from the gallery: it can be downloaded again.
    old = re.fullmatch(r"chris1111[\\/]([\w -][\w. -]*)", previous)
    if old and previous.replace("/", "\\") != boot["PickerVariant"]:
        shutil.rmtree(os.path.join(oc_dir, "Resources", "Image", "chris1111", old.group(1)), ignore_errors=True)
    return oc_dir
