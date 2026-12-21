"""Algorithm identities for safe offline checkpoint reuse across local tool edits."""
from pathlib import Path
from .io import sha,encoded


def phase_signatures():
    root=Path(__file__).parent
    layout=[p.relative_to(root).as_posix() for p in sorted((root/'layout').glob('*.py'))]
    prefab_profiles=[p.relative_to(root).as_posix()for p in sorted((root/'prefab').rglob('*.py'))]
    prefab_templates=[p.relative_to(root).as_posix()for p in sorted((root/'targets').rglob('*'))if p.is_file()and p.suffix in ('.cs','.js','.ts','.shader','.effect')]
    creator_runtime=['code/js/code_host_cocos24.py','code/js/code_host_tween.py','code/js/code_host_tween24.py','code/js/code_host_tween_easing.py','targets/CreatorNodeEvents.cs','targets/CreatorNodeInputEvents.cs','targets/CreatorNodeClone.cs','targets/CreatorNodePool.cs','targets/CreatorComponentEvents.cs','targets/CreatorNodePointer.cs','pipeline/creator_node_hierarchy.py','pipeline/creator_runtime_module.py','pipeline/creator38_modules.py','pipeline/creator38_package.py','pipeline/creator38_generators.py',
                     'sources/creator_versions.py','sources/creator38-system-modules.cjs','sources/creator38-generators.cjs','sources/creator38-api.json',
                     'targets/CreatorViewport.js','targets/Creator38Startup.cs','targets/Creator38Modules.js','targets/Creator38Director.js','targets/Creator38Scheduler.js','targets/Creator38EventTarget.js','targets/Creator38ValueExports.js',
                     'targets/Creator38Exports.js','targets/CreatorCanvasProjection.cs','targets/CreatorRenderOutput.cs','targets/SourceEngineInput.cs',
                     'targets/SourceEngineNodes.cs','targets/CreatorNodeScene.cs','targets/CreatorNodeHierarchy.cs','targets/Creator24NodeHierarchy.cs',
                     'targets/Creator38NodeHierarchy.cs','targets/CreatorNodeTransform.cs','targets/Creator24NodeTransform.cs','targets/Creator38NodeTransform.cs','targets/SourcePackageStartup.cs','targets/SourceSceneLifecycle.cs','targets/SourceComponentTimers.cs','targets/CreatorLocalStorage.cs','targets/SourceComponentViews.cs','targets/CreatorNetworkValues.cs','targets/CreatorHttpRequests.cs','targets/CreatorWebSockets.cs']
    creator_runtime += ['code/js/code_draft_globals.py', 'code/js/code_draft_library.py',
                        'code/js/code_draft_objects.py', 'code/js/code_draft_values.py']
    creator_runtime += ['pipeline/creator_member_evidence.py', 'sources/creator-declarations.cjs', 'targets/CreatorMemberVerification.cs']
    creator_runtime += ['pipeline/creator_asset_packages.py', 'sources/creator24-bundle-entries.cjs', 'sources/creator24-bundle-preload.cjs', 'targets/CreatorAssetManager.js', 'targets/Creator24AssetManager.js', 'targets/Creator38AssetManager.js', 'targets/CreatorAssetPackages.cs']
    creator_runtime += ['targets/unity_namespaces.py', 'code/js/code_drafts.py', 'code/js/typed_decisions.py','sources/typed-decisions.cjs','code/js/component_callbacks.py','code/js/script_registration.py','sources/component-callbacks.cjs','sources/component-flows.cjs','code/js/operation_flows.py','code/js/operation_closures.py','code/js/native_metrics.py','code/js/native_fields.py', 'code/js/native_methods.py','code/js/data_tables.py','sources/data-tables.cjs','code/js/native_work.py','code/js/framework_work.py','sources/platform-facades.cjs','sources/module-functions.cjs','pipeline/business_scripts.py','pipeline/creator_spine43.py','targets/CreatorSpine43Importer.cs','targets/CreatorSpine43Driver.cs','targets/CreatorSpine43DataAsset.cs','targets/CreatorSpine43FrameCache.cs','targets/CreatorSkeletonMesh.cs','assets/spine_format/json42.py','assets/spine_format/json43.py','assets/spine_format/binary38.py','assets/spine_format/json38.py','pipeline/creator_asset_graphs.py', 'pipeline/creator_loadable_assets.py', 'targets/CreatorAssetBuild.cs', 'targets/CreatorAssetIndex.cs', 'targets/CreatorAssetLoading.js', 'targets/CreatorContent.cs','pipeline/content_package.py', 'pipeline/creator_materials.py', 'targets/NativeAssetAdoption.cs', 'targets/CreatorLoadedAssets.cs', 'targets/CreatorLaunchLocation.cs']
    creator_runtime += ['pipeline/creator_animation_playback.py','targets/CreatorAnimationPlayback.js','targets/Creator24Animation.js','targets/Creator38Animation.js','targets/CreatorAnimationPlayback.cs','targets/CreatorAnimationCurves.cs','targets/NativeEulerAnimation.cs','targets/CreatorAnimationImporter.cs','pipeline/creator38_animation_clips.py','targets/Creator38ClipImporter.cs']
    creator_runtime += ['pipeline/creator_system.py','targets/CreatorSystem.cs','targets/Creator24System.cs','targets/Creator38System.cs']
    creator_runtime += ['pipeline/creator24_effects.py','pipeline/creator34_effects.py','targets/Creator24Renderer.js','targets/Creator24Button.js','targets/Creator38Renderer.js','targets/CreatorCustomGraphic.cs']
    creator_runtime += ['targets/CreatorRenderTextures.cs','targets/CreatorRuntimeFrames.cs','targets/CreatorFrameImage.cs','targets/CreatorSpriteMaterial.cs','targets/CreatorSpineMaterial.cs','targets/CreatorRichMarkup.cs','targets/CreatorSubtreeCamera.cs','targets/CreatorCamera24.cs']
    creator_runtime += ['targets/CreatorRuntimeTexture.cs','targets/Creator24Texture.cs','targets/Creator38Texture.cs']
    creator_runtime += ['targets/Creator24AudioEngine.cs','targets/Creator24CollisionManager.cs','targets/Creator24Scheduler.cs','targets/Creator24Director.cs']
    creator_runtime += ['targets/CreatorSystemInput.cs','targets/Creator24KeyboardCodes.cs','targets/Creator38KeyboardCodes.cs','targets/CreatorVectorMath.cs']
    creator_runtime += ['pipeline/creator_component_types.py', 'sources/creator_component_state.py', 'targets/CreatorComponentState.cs','targets/CreatorComponentVisuals.cs','targets/CreatorComponentControls.cs','targets/CreatorComponentMedia.cs','targets/CreatorAuthored.cs','targets/CreatorDrawing.cs','targets/CreatorMaskShape.cs','targets/materials/creator_mask/CreatorMaskAlpha.shader','targets/CreatorSpinePlayback.cs','targets/CreatorComponentTypes.cs', 'targets/CreatorWidget.cs', 'targets/Creator38ComponentLifecycle.cs', 'targets/NativeStaticLayoutCompletion.cs',
                        'targets/NativeRectConstraints.cs','targets/NativeInputBlockerSurface.cs','targets/SourceComponentImporter.cs','targets/RecoveredSourceNode.cs']
    groups={
        'package':[*layout,*creator_runtime,'pipeline/package.py','pipeline/package_modules.py','pipeline/package_startup.py','pipeline/package_engine_api.py','pipeline/creator_module_library.py','pipeline/creator_package_surface.py','pipeline/creator_api_families.py','sources/creator24-api.json','sources/creator24-class-members.cjs','sources/cocos-member-scan.cjs','sources/cocos-module-graph.cjs','sources/cocos-published-members.cjs','sources/cocos-api-modules.cjs','sources/cocos-engine-scope.cjs','sources/cocos-touch-input.cjs','sources/cocos-value-types.cjs','sources/source-offsets.cjs','sources/acorn.cjs','pipeline/package_code.py','code/js/code_model.py','code/js/code_emit.py','code/js/code_draft_render.py','code/js/code_math.py','code/js/code_presentation.py','code-facts.cjs','numeric-descriptors.cjs','module-context.cjs','inputs.py','sources/code.py','sources/index-modules.cjs','sources/containers.py','sources/cache.py','pipeline/handoff_package.py','pipeline/creator_native_components.py','prefab/prefab_completeness.py','sources/creator24-components.json','sources/creator38-components.json','pipeline/replan.py','pipeline/post_format.py'],
        'inspect':['io.py','inputs.py',*[p.relative_to(root).as_posix() for p in sorted((root/'sources').glob('*.py'))]],
        'normalize':['io.py','sources/creator_component_state.py','normalize.py','prefab/prefab_completeness.py','sources/cocos34.py','sources/cocos34_graphs.py','sources/cocos38.py','sources/cocos38_graphs.py','sources/cocos38_prefabs.py','sources/creator3_controls.py',*[p.relative_to(root).as_posix() for p in sorted((root/'assets').glob('*.py'))]],
        'UnityProject-plan':['code/js/class_shapes.py','sources/class-shapes.cjs', 'sources/native-methods.cjs', 'sources/source-bindings.cjs','assets/creator_atlas.py','cocos/source_system_font_preparation.py','sources/launch_scene.py','sources/engine_facts.py','sources/engine-facts.cjs','sources/acorn.cjs','targets/GenerateCoreTextSdf.swift','io.py','targets/unity.py','targets/native_controls.py','targets/substitutes.py','shader/creator3_sprite_effects.py','targets/common.py','targets/prefabs.py','targets/progress.py','assets/animation.py',*prefab_profiles,*prefab_templates,*layout],
        'emit':[*prefab_profiles,*prefab_templates,'targets/dynamic_ui.py','targets/layout.py','pipeline/project_model.py']
    }
    # Include only actual dependencies present in this distribution.
    result = {name:dict(sha256=sha(encoded(files)),files=files) for name,paths in groups.items()
            for files in [{p:sha((root/p).read_bytes()) for p in [*paths,'signatures.py','structured.py','names.py'] if (root/p).is_file()}]}

    from .pipeline.creator_member_evidence import provider
    declarations = {v: provider(v)[0] for v in ('24', '38')}
    result['package']['sha256'] = sha(encoded([result['package']['files'], declarations]))
    result['package']['declarationProviders'] = declarations

    from .stage_contracts import source_contracts
    result.update(source_contracts())
    return result
