"""Keep the POSIX launcher executable in source archives built on Windows."""
import os
from pathlib import Path
import tarfile
import tempfile

from setuptools import setup
from setuptools.command.sdist import sdist


class PortableSdist(sdist):
    def make_archive(self, base_name, format, **kwargs):
        archive = super().make_archive(base_name, format, **kwargs)
        if format != 'gztar' or self.dry_run:
            return archive
        # NTFS does not preserve Git's executable bit. Fix only the known
        # launcher in the generated tar; never extract or change source files.
        with tempfile.TemporaryDirectory(dir=Path(archive).parent) as directory:
            temporary = Path(directory) / 'source.tar.gz'
            with tarfile.open(archive, 'r:gz') as source, tarfile.open(temporary, 'w:gz') as target:
                for member in source:
                    parts = member.name.split('/')
                    if len(parts) == 2 and parts[-1] == 'start.sh' and member.isfile():
                        member.mode |= 0o111
                    stream = source.extractfile(member) if member.isfile() else None
                    try:
                        target.addfile(member, stream)
                    finally:
                        if stream:
                            stream.close()
            os.replace(temporary, archive)
        return archive


setup(cmdclass={'sdist': PortableSdist})
