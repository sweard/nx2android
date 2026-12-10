package org.nx2a;

import java.io.DataInputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.RandomAccessFile;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.Collections;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Imported libraries have immutable names so a new import cannot replace a mapped file.
 * The activity publishes the returned basename and selection together in private preferences. */
final class VulkanDriverStore {
    static final int MAX_BYTES = 256 * 1024 * 1024;
    private static final Pattern VERSION = Pattern.compile("(?i)(?:^|[^a-z0-9])(v[0-9]+(?:\\.[0-9]+)*(?:-r[0-9]+)?)(?=$|[^a-z0-9])");
    private final File directory;

    VulkanDriverStore(File directory) { this.directory = directory; }

    File imported(String name) {
        return name.matches("libgpu-[0-9a-f-]{36}\\.so") ? new File(directory, name) : null;
    }

    File selected(Map<String, ?> preferences) {
        Object name = preferences.containsKey("selected") ? preferences.get("selected") : preferences.get("file");
        return name instanceof String ? imported((String)name) : null;
    }

    static String suggestedVersion(String filename) {
        Matcher match = VERSION.matcher(filename);
        return match.find() ? match.group(1).toUpperCase(Locale.ROOT) : "";
    }

    // The previous APK kept one file/label pair. Keep reading it as a catalog entry.
    // New selections use a separate key, so switching away never loses this entry.
    Map<File, String> drivers(Map<String, ?> preferences) {
        Map<File, String> entries = new LinkedHashMap<>();
        Object legacy = preferences.get("file");
        if (legacy instanceof String) {
            File file = imported((String)legacy);
            if (file != null && file.isFile()) {
                Object label = preferences.get("label");
                String name = label instanceof String ? (String)label : "driver.so";
                String version = suggestedVersion(name);
                entries.put(file, version.isEmpty() ? name : version);
            }
        }
        for (Map.Entry<String, ?> p : preferences.entrySet()) {
            File file = imported(p.getKey());
            if (file != null && file.isFile() && p.getValue() instanceof String)
                entries.put(file, (String)p.getValue());
        }
        return entries;
    }

    // Remove both catalog formats in one preference commit. Recheck the live catalog
    // at confirmation time: the list displayed by the dialog is only a snapshot.
    Set<String> removalKeys(Map<String, ?> preferences, File file) {
        Map<File, String> entries = drivers(preferences);
        if (entries.size() < 2 || !entries.containsKey(file)) return Collections.emptySet();
        Set<String> keys = new HashSet<>();
        keys.add(file.getName());
        if (file.getName().equals(preferences.get("file"))) {
            keys.add("file");
            keys.add("label");
        }
        if (file.equals(selected(preferences))) keys.add("selected");
        return keys;
    }

    // A driver handed to the native loader keeps its path until the next cold start.
    // cleanAtLaunch also retries an unlink that failed after the catalog was saved.
    void deleteUnused(File removed, File launched) {
        if (!removed.equals(launched)) {
            removed.delete();
            pending(removed).delete();
        }
    }

    void cleanAtLaunch(Set<File> registered) {
        File[] files = directory.listFiles();
        if (files == null) return;
        for (File file : files) {
            String name = file.getName();
            if (name.endsWith(".pending")) name = name.substring(0, name.length() - ".pending".length());
            File library = imported(name);
            if (library != null && !registered.contains(library)) file.delete();
        }
    }

    static File pending(File file) { return new File(file.getPath() + ".pending"); }

    static boolean canLaunch(File file) {
        return file != null && file.isFile() && file.canRead() && !pending(file).exists();
    }

    static final class ImportException extends IOException {
        final String chinese;

        ImportException(String english, String chinese) {
            super(english);
            this.chinese = chinese;
        }
    }

    File copy(InputStream stream) throws IOException {
        if (stream == null) throw new ImportException("Unreadable document", "无法读取此文件。");
        DataInputStream in = new DataInputStream(stream);
        byte[] header = new byte[64];
        in.readFully(header);
        ByteBuffer elf = ByteBuffer.wrap(header).order(ByteOrder.LITTLE_ENDIAN);
        if (header[0] != 0x7f || header[1] != 'E' || header[2] != 'L' || header[3] != 'F'
                || header[4] != 2 || header[5] != 1 || header[6] != 1 || elf.getShort(16) != 3
                || elf.getShort(18) != 183 || elf.getInt(20) != 1 || elf.getShort(52) != 64)
            throw new ImportException("Select an Android arm64 shared library (.so).", "请选择 Android arm64 共享库（.so）文件。");
        File file = new File(directory, "libgpu-" + UUID.randomUUID() + ".so");
        if (!file.createNewFile()) throw new ImportException("Cannot create driver file", "无法创建驱动文件。");
        boolean ready = false;
        try {
            try (FileOutputStream out = new FileOutputStream(file)) {
                out.write(header);
                byte[] buffer = new byte[65536];
                int count, total = header.length;
                while ((count = in.read(buffer)) != -1) {
                    if (Thread.currentThread().isInterrupted()) throw new ImportException("Import cancelled", "导入已取消。");
                    if (count > MAX_BYTES - total) throw new ImportException("Driver exceeds the 256 MiB limit.", "驱动文件超过 256 MiB 大小限制。");
                    out.write(buffer, 0, count);
                    total += count;
                }
                out.getFD().sync();
            }
            checkSegments(file, elf);
            if (!file.setReadOnly()) throw new ImportException("Could not protect driver file", "无法将驱动文件设为只读。");
            ready = true;
            return file;
        } finally {
            if (!ready) file.delete();
        }
    }

    // The HAL is probed by Vulkan at startup. Reject truncated or non-loadable ELF files
    // before replacing the user's previous selection, including stripped ELF libraries.
    private static void checkSegments(File file, ByteBuffer elf) throws IOException {
        long offset = elf.getLong(32), size = file.length();
        int count = elf.getShort(56) & 0xffff;
        if (count == 0 || elf.getShort(54) != 56 || offset < 64 || offset > size - 56L * count)
            throw new ImportException("Invalid ELF program headers.", "ELF 程序头无效。");
        boolean code = false, dynamic = false;
        byte[] entry = new byte[56];
        ByteBuffer ph = ByteBuffer.wrap(entry).order(ByteOrder.LITTLE_ENDIAN);
        try (RandomAccessFile in = new RandomAccessFile(file, "r")) {
            in.seek(offset);
            for (int i = 0; i < count; i++) {
                in.readFully(entry);
                long start = ph.getLong(8), bytes = ph.getLong(32);
                if (bytes < 0 || (bytes > 0 && (start < 0 || start > size - bytes)))
                    throw new ImportException("Truncated driver file.", "驱动文件不完整。");
                if (ph.getInt(0) == 1 && (ph.getInt(4) & 1) != 0 && bytes > 0) code = true;
                if (ph.getInt(0) == 2 && bytes >= 16) dynamic = true;
            }
        }
        if (!code || !dynamic) throw new ImportException("Missing shared library segments.", "缺少必要的共享库程序段。");
    }
}
