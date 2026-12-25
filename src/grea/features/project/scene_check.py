"""Command that holds the 3D scenes of a Unity project against a budget."""

import argparse


def run(args):
    from grea.development.scene.check import check

    return check(args.out, budget=args.budget, project=args.project, platform=args.platform, running=args.measured or ())


def command():
    from grea.contracts.command import Command, command_help, structured
    from grea.contracts.scene_budget import CONTRACT, PLATFORMS
    from grea.development.result import development_result

    parser = argparse.ArgumentParser()
    parser.add_argument("--budget", metavar="FILE", help=f"{CONTRACT} JSON: the project, its scenes, the limits of each platform and problems from before. Default: built-in limits that are only examples")
    parser.add_argument("--project", help="Unity project to read. Default: the one named in the budget")
    parser.add_argument("--platform", choices=PLATFORMS, help="Platform whose limits, texture settings and picture settings count. Default: the one named in the budget")
    parser.add_argument("--measured", action="append", metavar="PATH", help="What a running game measured at the views of the budget: the output of qa progression-suite --scene-budget, "
                        "a views.jsonl, or the log of a device with GREA-SCENE lines; repeatable")
    parser.add_argument("--out", help="New directory outside of the project for index.html and scene-check.json; without it the first 200 findings are printed")
    command_help(parser,
                 conditions=("Unity is not started and no build is needed. Scenes, Prefabs and materials must be saved as text (Force Text).",
                             "Everything that stands in a scene and is switched on is added up, near and far. What a camera sees at once, layers of transparent things and frame rates are only known in a running game: measure them with qa progression-suite --scene-budget and add --measured.",
                             "Meshes of Unity, FBX (binary), OBJ and glTF files are counted. Meshes made by code, terrains and other files are listed under notChecked.",
                             "Exit code 0: within the budget, or not more than \"allowed\". 1: something is over the budget, or a scene could not be read. 2 or 3: nothing could be checked."),
                 effects=("The project is only read. index.html shows the pictures from where they are; it holds no copy.",),
                 next_steps=("Every finding names what it comes from; start with the first. The page explains each kind in plain words.",
                             "To start with a project that is over its budget, copy allowedNow of scene-check.json to \"allowed\" of the budget and write down the reasons. Lower the values when canLower names them.",
                             "Put the command among the checks of grea project merge-gate."))
    return Command("project", "scene-check", (), parser, dict(command="project", action="scene-check"),
                   "Count triangles, draws, materials, texture memory, lights, shadows, effects, transparent things and particles of the 3D scenes and Prefabs of a Unity project, "
                   "add what a running game measured, and name what is over the budget and what it comes from.",
                   structured(lambda args: development_result(args, operation=run)))
