# libdmhost resolves these callbacks by their JVM names.
-keepclassmembers class org.nx2a.PauseActivity {
    void showPauseMenu();
}
-keepclassmembers class org.nx2a.ExternalActivity {
    void setPreferredGameRefreshRate(int);
    void openAudioMenu();
    void openExternalCanvasMenu();
    void openVulkanDriver();
    java.lang.String vulkanDriverForLaunch();
    void importLosslessDll();
}
-keepclassmembers class org.nx2a.KeyboardExternalActivity {
    byte[] readKeyboard(byte[],byte[],byte[],byte[],int,int);
}
-keepclassmembers class org.nx2a.CheckpointActivity {
    void checkpointStatus(int);
    void offerRuntimeCheckpoint();
    void offerCheckpoint();
}
-keepclassmembers class org.nx2a.GameActivity {
    void setPreferredGameRefreshRate(int);
    void openVulkanDriver();
    java.lang.String vulkanDriverForLaunch();
    void importLosslessDll();
    byte[] readKeyboard(byte[],byte[],byte[],byte[],int,int);
}

# The JNI exports use name-based registration. Preserve only the native declarations
# and their owning class names, while allowing unrelated members to be optimized.
-keepclasseswithmembers,allowoptimization,includedescriptorclasses class org.nx2a.** {
    native <methods>;
}
