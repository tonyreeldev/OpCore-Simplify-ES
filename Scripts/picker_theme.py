"""Default OpenCanopy theme of the boot picker: Flavours-MyDisk, by chris1111.

Its repository has no license, so it is downloaded from the author's release instead of being included here.
"""
import os
import zipfile

from Scripts import integrity_checker

NAME = "Flavours-MyDisk"
URL = "https://github.com/chris1111/My-Simple-OC-Themes/releases/download/Archive_New-Themes/Flavours-MyDisk.zip"
SHA256 = "0bb8649d9cf02b1754ed250d812ca9e72ed3817b03612e234295f33006d76f49"
VARIANT = "chris1111\\Flavours-MyDisk"
USE_FLAVOUR_ICON = 0x80  # OC_ATTR_USE_FLAVOUR_ICON: a different icon for each system


def install(fetcher, cache_dir, oc_dir, boot):
    """Adds the theme to an EFI/OC folder and selects it in config.plist's Misc > Boot.

    It is only decoration: without it the EFI keeps OpenCore's own theme. Returns whether it was applied.
    """
    package = os.path.join(cache_dir, NAME + ".zip")
    try:
        if not os.path.isfile(package) or integrity_checker.IntegrityChecker().get_sha256(package) != SHA256:
            if not fetcher.download_and_save_file(URL, package, SHA256):
                raise OSError("no se pudo descargar")
        with zipfile.ZipFile(package) as archive:
            for member in archive.infolist():
                if member.filename.startswith("Resources/") and not member.filename.endswith(".DS_Store"):
                    archive.extract(member, oc_dir)
    except (OSError, zipfile.BadZipFile) as error:
        print("No se aplicó el tema {} ({}). Se usará el de OpenCore.".format(NAME, error))
        return False
    boot["PickerVariant"] = VARIANT
    boot["PickerAttributes"] = boot.get("PickerAttributes", 0) | USE_FLAVOUR_ICON
    return True
