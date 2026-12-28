"""Commands that bring a scene built on a web page with three.js into a Unity project."""

import argparse


def _read(args):
    from grea.development.web_scene.read import read

    return read(args.site, args.out, page=args.page, setup=args.setup, size=args.size, timeout=args.timeout, browser=args.browser)


def _import(args):
    from grea.development.web_scene.build import build

    return build(args.read, args.project, args.out, args.unity_editor, name=args.name, folder=args.folder, replace_edited=args.replace_edited, timeout=args.timeout)


def commands():
    from grea.contracts.command import Command, command_help, structured
    from grea.development.result import development_result

    parser = argparse.ArgumentParser()
    parser.add_argument("--site", required=True, metavar="DIR", help="Folder with the page and everything that it loads, three.js included")
    parser.add_argument("--page", default="index.html", help="Page inside of the folder. Default: index.html")
    parser.add_argument("--setup", metavar="FILE", help="JavaScript that is run in the loaded page and sets window.greaScene, for a page that does not do it itself; its last expression may be a promise")
    parser.add_argument("--size", default="750x1334", help="Width and height of the pictures that are compared later. Default: 750x1334")
    parser.add_argument("--browser", metavar="PATH", help="Chrome, Edge or Chromium. Default: an installed one")
    parser.add_argument("--timeout", type=int, default=180, help="Seconds until the page has to be read. Default: 180")
    parser.add_argument("--out", required=True, help="New directory for the meshes, pictures, shaders, views and read.json")
    command_help(parser,
                 conditions=("The page sets window.greaScene = { THREE, scene, camera, renderer } when everything has loaded. step(seconds) is optional and moves the time of the page on; "
                             "without it everything stands still in Unity. views is optional: [{ name, position: [x, y, z], target: [x, y, z], fov }], the places for the pictures.",
                             "three.js 152 or later with a WebGLRenderer, NoToneMapping, one unit for one meter. Basic, Lambert, Standard, Physical and Shader materials; onBeforeCompile on Basic and Lambert.",
                             "The page runs in an own invisible browser and may load nothing from other computers.",
                             "Exit code 0: everything was read. 1: the page has something that would look different in Unity, listed under problems. 2 or 3: the page was not read."),
                 effects=("The folder of the page is only read.",),
                 next_steps=("Change what problems names on the page and read it again; decide whether the things under notes matter.",
                             "Import the directory with grea asset web-scene-import."))
    yield Command("asset", "web-scene-read", (), parser, dict(command="asset", action="web-scene-read"),
                  "Read a scene built with three.js from its page: meshes, places, pictures, lights and the code of its materials, translated into Unity shaders, with pictures to compare.",
                  structured(lambda args: development_result(args, operation=_read)))

    parser = argparse.ArgumentParser()
    parser.add_argument("--read", required=True, metavar="DIR", help="Output of grea asset web-scene-read")
    parser.add_argument("--project", required=True, help="Closed Unity project that gets the scene")
    parser.add_argument("--name", required=True, help="Name of the scene and its folder: letters, digits, - and _")
    parser.add_argument("--folder", default="Assets/WebScenes", help="Folder of the project that gets the folder of the scene. Default: Assets/WebScenes")
    parser.add_argument("--unity-editor", required=True, metavar="PATH", help="Matching Unity Editor executable")
    parser.add_argument("--replace-edited", action="store_true", help="Also replace files of an earlier import that were changed in Unity since; they are kept below --output")
    parser.add_argument("--timeout", type=int, default=1800, help="Seconds that Unity may take. Default: 1800")
    parser.add_argument("--out", required=True, help="New directory outside of the project for the pictures, the comparison, import.json and what was replaced")
    command_help(parser,
                 conditions=("Works with the built-in pipeline and URP, in linear and gamma color. The Editor of the project must be closed, and Unity needs a graphics card for the pictures.",
                             "The materials keep the light of the page as fixed numbers. Only Standard and Physical materials react to the lights of Unity.",
                             "The scene stays at the origin: moving its root moves the light and the shadow picture away from it.",
                             "Exit code 0: imported and every view is close to the page. 1: imported, but a view differs or no picture was taken. 2 or 3: not imported, the project is as before."),
                 effects=("Writes <folder>/<name>/ in the project: a scene, meshes, materials, shaders and pictures. A second import keeps the identity of the files.",
                          "What was changed or added there by hand stops the import; work in a scene or Prefab of your own that uses the files."),
                 next_steps=("Look at compare/index.html: the page is on the left, Unity on the right.",
                             "Hold the scene against the budget with grea project scene-check. A phone has to be measured on a phone."))
    yield Command("asset", "web-scene-import", (), parser, dict(command="asset", action="web-scene-import"),
                  "Make a Unity scene with meshes, materials and shaders of a page that was read, and compare both from the same places.",
                  structured(lambda args: development_result(args, operation=_import)))
