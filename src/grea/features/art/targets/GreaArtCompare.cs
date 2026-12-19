// Photograph interfaces, replace their pictures, and photograph them again, in one Editor session of a project copy.
// Copied into a disposable project copy by `grea art compare`; never into the user's own project.
using System;
using System.IO;
using UnityEditor;
using UnityEngine;

namespace GreaArtTools
{
    public static class GreaArtCompare
    {
        public static void Run()
        {
            int code = 0;
            try
            {
                Shoot("-greaArtBefore");
                GreaArtBatch.Apply(JsonUtility.FromJson<GreaArtBatch.Job>(File.ReadAllText(GreaArtBatch.Argument("-greaArtJob"))));
                AssetDatabase.Refresh();
                Shoot("-greaArtAfter");
            }
            catch (Exception error) { Debug.LogError("GREA_ART_FAILED " + error); code = 1; }
            EditorApplication.Exit(code);
        }

        static void Shoot(string argument) =>
            GreaAnalyzePrefabShots.Shoot(JsonUtility.FromJson<GreaAnalyzePrefabShots.Spec>(File.ReadAllText(GreaArtBatch.Argument(argument))));
    }
}
