package org.integritylens.api;

import com.fasterxml.jackson.annotation.JsonProperty;
import org.springframework.boot.context.properties.ConfigurationProperties;

@ConfigurationProperties("integritylens.archive")
record ArchiveProperties(int maxArchiveSizeBytes, int maxUncompressedSizeBytes, int maxFileSizeBytes,
                         int maxEntries, int maxDepth) {
    ArchiveProperties {
        if (maxArchiveSizeBytes <= 0 || maxUncompressedSizeBytes <= 0 || maxFileSizeBytes <= 0
                || maxEntries <= 0 || maxDepth <= 0) {
            throw new IllegalArgumentException("Archive limits must be positive");
        }
    }

    @JsonProperty
    public int javaVersion() {
        return 17;
    }
}
