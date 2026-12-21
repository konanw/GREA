mergeInto(LibraryManager.library, {
    // Copies the files below Application.persistentDataPath to the browser's database once the current frame has ended.
    // Several calls in one frame make one copy. A host that brings its own file system (unityFileSystemInit) keeps its files itself.
    GreaPersistFiles: function () {
        var root = Module.__unityIdbfsMount;
        if (root && root.mount) IDBFS.queuePersist(root.mount);
    }
});
