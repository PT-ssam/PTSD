package com.ptssam.backendapi.domain.projects.repository;

final class FileArtifactPaths {
    private FileArtifactPaths() {}

    // 원본 키에서 새 경로만 추출한다. 기존 해시 경로의 산출물은 projectId/fileId 경로에 있다.
    static String versionedDirectory(String storageKey) {
        return "substring(" + storageKey + " from '^([a-z0-9-]+/[0-9]{4}[.][0-9]{2}[.][0-9]{2}"
                + "/projects/[0-9]+/files/[0-9]+/[0-9a-f-]{36})/source[.][a-z0-9]+$')";
    }

    static String directory(String storageKey, String projectId, String fileId) {
        return "COALESCE(" + versionedDirectory(storageKey) + ", 'projects/' || "
                + projectId + " || '/files/' || " + fileId + ")";
    }

    static String documentKey(String retryKey, String storageKey) {
        return "COALESCE(" + retryKey + ", "
                + versionedDirectory(storageKey) + " || '/file-jobs/v1/parsed/doc.json')";
    }
}
