"""Command ownership for the analyze feature."""

import argparse

HELPERS = ("evidence_report",)
OPERATIONS = ("inspect_target",)
RECOVERY = "grea.features.analyze.recovery"
DEVELOPMENT = None


def _scan_package(args):
    from .analysis import scan_package

    return scan_package(args)


def _gameplay_evidence(args):
    from .analysis import gameplay_evidence

    return gameplay_evidence(args)


def _animation_previews(args):
    from .analysis import animation_previews

    return animation_previews(args)


def _report(args):
    from .analysis import report

    return report(args)


def analysis_commands():
    """The package analysis. Both commands are declared once here, for the command line and MCP alike."""
    from grea.contracts.command import Command, command_help, structured

    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="Original package you may analyse: APK, XAPK, plain wxapkg or an unpacked directory")
    parser.add_argument("--output", required=True, help="New directory for analysis.json; the package is only read")
    parser.add_argument("--remote", action="append", metavar="PATH",
                        help="Remote resources downloaded after start: a WeChat gamecaches folder with cacheList.json, the "
                             "__GAME_FILE_CACHE folder of a Unity mini game, a JSON index of url and path, or a CDN mirror "
                             "folder; repeatable. They are only read")
    command_help(parser, inputs=("Unity and Cocos Creator are counted in full; LayaAir, Egret and Cocos2d-x are only identified.",
                                 "Unity data and Creator bundles that live on a server are counted from --remote; without it they are listed as not covered.",
                                 "An encrypted WeChat package stops with the command that decrypts it."),
                 effects=("Reads the package where it is; nothing is unpacked or run. Writes only analysis.json.",),
                 conditions=("Exit code 0 means the analysis is complete; unknown values and their reasons are in the result.",
                             "Exit code 3 means nothing analysable was found, or the package must be prepared first."),
                 next_steps=("grea analyze report --analysis analysis.json --output DIR writes the HTML report.",))
    yield Command("analyze", "scan-package", ("scan-package",), parser, {},
                  "Identify the technology stack, platform facts and scale of an original game package, each with its evidence.",
                  structured(_scan_package))

    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="The same original package that scan-package read")
    parser.add_argument("--analysis", required=True, help="analysis.json from grea analyze scan-package for that package")
    parser.add_argument("--remote", action="append", metavar="PATH",
                        help="Remote resources as for scan-package; repeatable. Without it the remote files named in "
                             "analysis.json are used")
    parser.add_argument("--screens", action="append", metavar="DIR",
                        help="Folder of screenshots or recording frames (PNG, JPEG) for the art statistics; repeatable")
    parser.add_argument("--configs", metavar="DIR",
                        help="Plain config tables decoded by the project's own tools, one JSON file per table named after it")
    parser.add_argument("--output", required=True, help="New directory for gameplay-evidence.json and samples/")
    command_help(parser, inputs=("Cocos Creator and Unity: Prefab and scene text, bundle pictures, config tables and code strings. "
                                 "Other engines: code strings and loose pictures; give screenshots for the art.",
                                 "Unity objects are read with UnityPy, which the plugin installs on first use.",
                                 "Encoded configs are not decoded; their fields are taken from the code that reads them."),
                 effects=("Reads the package, the remote files, the screenshots and the plain configs where they are. Writes "
                          "gameplay-evidence.json and one contact sheet per art part below samples/.",),
                 conditions=("Exit code 0 means everything given was read; 1 means a part was not covered, listed in coverage; "
                             "3 means no text or code was found.",),
                 next_steps=("Write the verdict, loops, content, progression, monetization, art, competitors, strengths and weaknesses into judgments.json "
                             "as the grea-analyze skill describes, then grea analyze report --analysis A --gameplay "
                             "gameplay-evidence.json --judgments judgments.json --output DIR.",))
    yield Command("analyze", "gameplay-evidence", ("gameplay-evidence",), parser, {},
                  "Extract the evidence for gameplay, progression, monetization and art analysis: interface text, "
                  "config tables, products, system terms, content counts and picture statistics.",
                  structured(_gameplay_evidence))

    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="The same original package that scan-package read")
    parser.add_argument("--analysis", required=True, help="analysis.json from grea analyze scan-package for that package")
    parser.add_argument("--remote", action="append", metavar="PATH", help="Remote resources as for scan-package; repeatable. Without it "
                                                                           "the remote files named in analysis.json are used")
    parser.add_argument("--project", required=True, help="Converted or recovered Unity project of this game; it is only read, and its Spine runtime is used")
    parser.add_argument("--limit", type=int, default=24, help="Most previews to keep, characters and effects together (default 24)")
    parser.add_argument("--editor-path", help="Unity Editor executable; default: the installed supported version")
    parser.add_argument("--output", required=True, help="New directory for animations.json and gifs/")
    command_help(parser, inputs=("Spine skeletons come from the package; when the project's Spine runtime has another version, from the "
                                 "project's own Spine assets. Particle effects are the project's Prefabs with a ParticleSystem.",),
                 effects=("Renders a sample in a copy of the project with Unity in the background, then removes the copy. Writes "
                          "animations.json and one GIF and one still picture per preview.",),
                 conditions=("Exit code 0 means previews were written; 1 means a part was not covered, listed in coverage; 3 means "
                             "there was nothing to play or Unity could not run.",),
                 next_steps=("grea analyze report --animations animations.json puts them into the art section.",))
    yield Command("analyze", "animation-previews", ("animation-previews",), parser, {},
                  "Play a sample of the Spine skeletons and particle effects offscreen and write them as GIF files for the report.",
                  structured(_animation_previews))

    parser = argparse.ArgumentParser()
    parser.add_argument("--analysis", help="analysis.json from grea analyze scan-package")
    parser.add_argument("--evidence", help="evidence.json from grea analyze evidence-report, or its input file")
    parser.add_argument("--captures", action="append",
                        help="captures.json, pairs.json, keyframes.json or prefab-shots.json of the interface pictures and "
                             "recording; default: the path in the analysis' sections.captures")
    parser.add_argument("--gameplay", help="gameplay-evidence.json from grea analyze gameplay-evidence")
    parser.add_argument("--animations", help="animations.json from grea analyze animation-previews")
    parser.add_argument("--judgments", help="judgments.json (grea-analysis-judgments/1): the analyst's verdict, loops, "
                                            "content, progression, monetization, art, competitors, strengths and weaknesses; "
                                            "without it the report holds technical statistics only")
    parser.add_argument("--output", required=True, help="New directory for report/, report.zip and report.md")
    command_help(parser, effects=("Writes the report folder report/ (index.html with assets/ for styles, script and pictures), the same "
                                  "folder as report.zip, and report.md. The page loads nothing from the network.",
                                  "With --captures the interface pictures, recorded screens and compare.html go into the folder too; "
                                  "with --analysis it also writes analysis.json whose sections.captures points at the pairing."),
                 next_steps=("Open report/index.html in a browser, or pass report.zip on and open index.html after unpacking.",))
    yield Command("analyze", "report", ("report",), parser, {},
                  "Combine the package analysis and the analyst's evidence into one local HTML report.",
                  structured(_report))


def _captures(name):
    def run(args):
        from . import captures

        return getattr(captures, name)(args)

    return run


def capture_commands():
    """Recording keyframes and their pairing with interface pictures (second phase of the analysis)."""
    from grea.contracts.command import Command, command_help, structured

    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="Converted Unity project; it is only read")
    parser.add_argument("--output", required=True, help="New directory for ui-candidates.json")
    parser.add_argument("--code", action="append", help="Folder whose code and configuration are searched for Prefab names (default: the project's Assets, without Editor folders)")
    parser.add_argument("--windows", type=int, default=50, help="Most main windows chosen, one per feature (default 50)")
    command_help(parser, effects=("Reads Prefab text only; no Editor runs and nothing is written to the project.",
                                  "Groups interfaces into features by folder and chooses one main window per feature, only where one is credible; "
                                  "every score lists its reasons."),
                 conditions=("Exit code 3 means the project has no interface Prefab.",),
                 next_steps=("grea analyze prefab-shots --project PROJECT --candidates ui-candidates.json --output DIR",))
    yield Command("analyze", "ui-candidates", ("ui-candidates",), parser, {},
                  "Choose the main window of each feature of a converted Unity project by name, size and references, each reason scored.",
                  structured(_captures("ui_candidates")))

    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="Converted Unity project; it is copied first and never written")
    parser.add_argument("--output", required=True, help="New directory for prefab-shots.json and shots/")
    parser.add_argument("--candidates", help="ui-candidates.json; without it the main windows are chosen first")
    parser.add_argument("--windows", type=int, default=50, help="Most main windows chosen when --candidates is not given (default 50)")
    parser.add_argument("--all", action="store_true", help="Render every interface Prefab instead of the chosen main windows")
    parser.add_argument("--limit", type=int, default=500, help="Most Prefabs rendered with --all (default 500)")
    parser.add_argument("--size", default="750x1334", help="Picture size WIDTHxHEIGHT (default 750x1334, portrait)")
    parser.add_argument("--editor-path", help="Unity Editor executable (default: the installed GREA Editor version)")
    parser.add_argument("--timeout", type=int, help="Seconds allowed for the Editor run (default 600 + 3 per Prefab)")
    parser.add_argument("--keep-copy", action="store_true", help="Keep the project copy in the output directory")
    command_help(parser, inputs=("A project converted by GREA (Cocos) or recovered from Unity; other engines are not covered.",),
                 effects=("Clones the project into the output directory (APFS clone on macOS), adds the renderer there and runs Unity in batch mode without a window.",
                          "Pictures are transparent outside the interface; a Prefab that fails is recorded and the batch goes on."),
                 conditions=("Exit code 1 means some pictures are missing because the Editor stopped early.",
                             "Exit code 3 with status blocked means no Unity Editor was found."),
                 next_steps=("grea analyze pair-screens --keyframes KEYFRAMES --shots prefab-shots.json --output DIR",))
    yield Command("analyze", "prefab-shots", ("prefab-shots",), parser, {},
                  "Render the chosen main windows of a converted project offscreen, in a copy of the project, as transparent pictures.",
                  structured(_captures("prefab_shots")))

    parser = argparse.ArgumentParser()
    parser.add_argument("--recording", action="append", required=True,
                        help="Gameplay recording; give it more than once to join several recordings into one timeline")
    parser.add_argument("--output", required=True, help="New directory for keyframes.json and frames/")
    parser.add_argument("--crop", help="Game area as fractions l,t,r,b of the picture, or auto to drop plain borders")
    parser.add_argument("--exclude", action="append", metavar="SPAN",
                        help="Leave out what is not the game: a screen (S012), screens (S012-S015) or a time span "
                             "(12:30-12:45); the pictures are deleted, the other screens keep their ids; repeatable")
    parser.add_argument("--sample-fps", type=float, help="Pictures read per second (default 2)")
    parser.add_argument("--frame-width", type=int, help="Width the recording is read at (default 540)")
    parser.add_argument("--min-segment", type=float, help="Shortest scene in seconds; shorter ones are transitions (default 1)")
    parser.add_argument("--cut", type=float, help="Mean grey difference to the previous picture that starts a scene (default 18)")
    parser.add_argument("--drift", type=float, help="Mean grey difference to the scene's first picture that starts a scene (default 28)")
    parser.add_argument("--timeout", type=float, default=3600, help="Seconds allowed to decode each recording")
    command_help(parser, inputs=("Any engine: the keyframes do not need a converted project.",),
                 effects=("Reads each recording once with the locked ffmpeg; writes one keyframe per steady scene and keyframes.json.",
                          "The recordings and keyframes stay in the output directory and are never published.",
                          "Look through frames/ before passing anything on: a recording can show other apps or messages; leave them out with --exclude."),
                 conditions=("Exit code 3 means no scene stayed steady long enough to keep a keyframe.",),
                 next_steps=("grea analyze pair-screens --keyframes keyframes.json --shots PICTURES --output DIR",))
    yield Command("analyze", "video-keyframes", ("video-keyframes",), parser, {},
                  "Cut gameplay recordings into scenes and keep one steady keyframe per distinct screen.",
                  structured(_captures("video_keyframes")))

    parser = argparse.ArgumentParser()
    parser.add_argument("--keyframes", required=True, help="keyframes.json from grea analyze video-keyframes, or its directory")
    parser.add_argument("--shots", required=True, help="prefab-shots.json, or a directory of interface pictures (PNG with transparency)")
    parser.add_argument("--output", required=True, help="New directory for pairs.json, compare.html and thumbs/")
    parser.add_argument("--top", type=int, help="Candidates kept per recorded screen (default 3)")
    parser.add_argument("--prefilter", type=int, help="Pictures scored in full per screen after the quick pass (default 30)")
    command_help(parser, effects=("Scores every recorded screen against the pictures with SSIM, edges, colour and a hash; no model is used.",
                                  "Writes pairs.json and compare.html, where a person picks the right picture and exports decisions.json."),
                 conditions=("Exit code 3 means there was no recorded screen or no usable picture.",),
                 next_steps=("grea analyze confirm-pairs --pairs pairs.json --decisions decisions.json --output DIR",))
    yield Command("analyze", "pair-screens", ("pair-screens",), parser, {},
                  "Pair recorded screens with interface pictures by computed similarity, for a person to confirm.",
                  structured(_captures("pair_screens")))

    parser = argparse.ArgumentParser()
    parser.add_argument("--pairs", required=True, help="pairs.json from grea analyze pair-screens, or its directory")
    parser.add_argument("--decisions", required=True, help="decisions.json exported from compare.html, or written by an agent with by: model")
    parser.add_argument("--output", required=True, help="New directory for the confirmed pairs.json and compare.html")
    command_help(parser, effects=("Records each decision next to the scores; a person's decision is never replaced by a model's.",),
                 conditions=("Decisions made on another pairs.json are refused.",))
    yield Command("analyze", "confirm-pairs", ("confirm-pairs",), parser, {},
                  "Record which interface picture a person (or a model, marked as such) confirmed for each recorded screen.",
                  structured(_captures("confirm_pairs")))


def captures_command():
    from grea.contracts.command import Command, command_help, structured

    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, help="New directory for captures.json and the results of each part")
    parser.add_argument("--analysis", help="analysis.json from grea analyze scan-package; its engine decides what is covered")
    parser.add_argument("--source", help="Original package; a Cocos package is converted with workflow to-project when no --project is given")
    parser.add_argument("--project", help="Converted or recovered Unity project; it is copied before rendering and never written")
    parser.add_argument("--recording", action="append", help="Gameplay recording; repeatable, joined into one timeline")
    parser.add_argument("--crop", help="Game area of the recordings as fractions l,t,r,b, or auto")
    parser.add_argument("--exclude", action="append", metavar="SPAN",
                        help="Leave out what is not the game: a screen (S012), screens (S012-S015) or a time span "
                             "(12:30-12:45); the pictures are deleted, the other screens keep their ids; repeatable")
    parser.add_argument("--windows", type=int, default=50, help="Most main windows chosen and rendered, one per feature (default 50)")
    parser.add_argument("--editor-path", help="Unity Editor executable (default: the installed GREA Editor version)")
    command_help(parser, inputs=("Interface pictures need a Unity project: given with --project, or converted from a Cocos package. "
                                 "Other engines are marked not covered; the recording part works for any engine.",),
                 effects=("Runs ui-candidates, prefab-shots, video-keyframes and pair-screens as far as the inputs allow, each in its own folder.",
                          "Only the chosen main windows are rendered and paired; recorded screens without one are listed as not found."),
                 conditions=("Exit code 1 means a part is missing (not covered, no Editor, or the Editor stopped early); the reason is in captures.json.",
                             "Exit code 3 means nothing could be checked or covered."),
                 next_steps=("grea analyze report --analysis analysis.json --captures captures.json --output DIR",))
    yield Command("analyze", "captures", ("captures",), parser, {},
                  "Interface pictures and recording comparison in one step: candidates, offscreen pictures, keyframes and pairs, as far as covered.",
                  structured(_captures("captures")))


def declared_commands():
    from grea.features.adapters import core_commands, helper_commands, stage_commands

    yield from analysis_commands()
    yield from capture_commands()
    yield from captures_command()
    yield from core_commands("analyze", OPERATIONS)
    yield from helper_commands("analyze", HELPERS)
    if RECOVERY:
        yield from stage_commands("analyze", RECOVERY, "recovery")
    if DEVELOPMENT:
        yield from stage_commands("analyze", DEVELOPMENT, "development")
