"""Select optional adapter sources without modifying the runtime's sources."""
from pathlib import Path
from .totk_fsr4 import fsr4_profile

PROFILES = (fsr4_profile,)


def sources(capability, title, main):
    for profile in PROFILES:
        if profile.CAPABILITY == capability and profile.supports_build(title, main):
            directory = Path(profile.__file__).parent
            return tuple(directory / name for name in profile.SOURCES)
    raise ValueError(f'no {capability} adapter registered for {title} / {main}')
