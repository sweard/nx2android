"""FSR4 and QNN libraries owned by the APK when replacing its Vulkan driver."""
QNN_LIBRARIES = ('libQnnSystem.so', 'libQnnHtp.so', 'libQnnHtpV81.so',
                 'libQnnHtpV81Stub.so', 'libQnnHtpV81Skel.so', 'libQairtHtpV81Skel.so')
LIBRARIES = ('libgame_fsr4.so', *QNN_LIBRARIES)
