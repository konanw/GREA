using System;
using UnityEngine;
using UnityEngine.SceneManagement;

/// <summary>Draws 60 frames a second while somebody plays. After a few quiet seconds the good town goes down to 20; the
/// faulty one, which FIXTURE_FAULT=1 opens, does not.</summary>
public sealed class TownGame : MonoBehaviour
{
    public bool rests = true;
    public float restsAfter = 3;
    float quietSince;

    void Start()
    {
        Application.targetFrameRate = 60;
        if (rests && Environment.GetEnvironmentVariable("FIXTURE_FAULT") == "1")
            SceneManager.LoadScene("Faulty");
    }

    void Update()
    {
        if (Input.anyKey || Input.touchCount > 0)
            quietSince = Time.realtimeSinceStartup;
        Application.targetFrameRate = rests && Time.realtimeSinceStartup - quietSince > restsAfter ? 20 : 60;
    }
}
