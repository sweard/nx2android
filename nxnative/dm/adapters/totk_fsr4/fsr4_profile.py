"""Build and data requirements for the Tears of the Kingdom FSR4 adapter."""

TITLE = '0100F2C0115B6000'
MAIN = '277178b7dba1b6d4949a84778d4abc58'
CAPABILITY = 'fsr4'
SOURCES = ('render.c', 'settings.c', 'pacing.c')
UPSCALE_PASSES = 'general/1080/performance'
PAYLOAD_FILES = ('motion.spv', 'nf4_k1h.bin', f'{UPSCALE_PASSES}/initializers.bin',
                 *(f'{UPSCALE_PASSES}/pass-{n:02}.spv' for n in range(29)))


def supports_build(title, main):
    return (title, main) == (TITLE, MAIN)
