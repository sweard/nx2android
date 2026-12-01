"""Assets used by the Tears of the Kingdom 1.4.3 Vulkan adapter."""
TITLE = '0100F2C0115B6000'
MAIN = '277178b7dba1b6d4949a84778d4abc58'
QNN_LIBRARIES = ('libQnnSystem.so', 'libQnnHtp.so', 'libQnnHtpV81.so',
                 'libQnnHtpV81Stub.so', 'libQnnHtpV81Skel.so', 'libQairtHtpV81Skel.so')
LIBRARIES = ('libgame_fsr4.so', *QNN_LIBRARIES)
