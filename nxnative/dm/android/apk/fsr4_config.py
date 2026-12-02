"""Assets used by the Tears of the Kingdom 1.4.3 Vulkan adapter."""
TITLE = '0100F2C0115B6000'
MAIN = '277178b7dba1b6d4949a84778d4abc58'
QNN_LIBRARIES = ('libQnnSystem.so', 'libQnnHtp.so', 'libQnnHtpV81.so',
                 'libQnnHtpV81Stub.so', 'libQnnHtpV81Skel.so', 'libQairtHtpV81Skel.so')
LIBRARIES = ('libgame_fsr4.so', *QNN_LIBRARIES)
UPSCALE_PASSES = 'general/1080/performance'
PAYLOAD_FILES = ('motion.spv', 'nf4_k1h.bin', f'{UPSCALE_PASSES}/initializers.bin',
                 *(f'{UPSCALE_PASSES}/pass-{n:02}.spv' for n in range(29)))
