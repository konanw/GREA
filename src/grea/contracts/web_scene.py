"""What grea asset web-scene-read writes and web-scene-import takes, and the words for what a page cannot bring along."""

READ = "grea-web-scene/1"
IMPORTED = "grea-web-scene-import/1"

# A page with one of these is not imported: the scene would silently look different.
PROBLEMS = {
    "TEXTURE_KIND": "Only plain pictures are carried over, no cube, 3D, video or render target textures.",
    "TEXTURE_NOT_LOADED": "The picture was not loaded when the page said it was ready. Set window.greaScene after everything has loaded.",
    "TEXTURE_NOT_8_BIT": "Only pictures with 8 bits for each color are carried over.",
    "TEXTURE_CHANGES": "The page exchanges this texture while it runs.",
    "MATERIAL_KIND": "Use MeshBasicMaterial, MeshLambertMaterial, MeshStandardMaterial, MeshPhysicalMaterial or ShaderMaterial.",
    "BLENDING": "Use normal, additive, multiply or no blending, without premultipliedAlpha.",
    "WIREFRAME": "Lines of a mesh are not carried over.",
    "CLIPPING_PLANES": "Clipping planes are not carried over; cut the geometry.",
    "MAP_NOT_CARRIED": "Basic and Lambert materials bring only \"map\" along.",
    "STANDARD_WITH_OWN_CODE": "A standard material becomes the standard material of Unity, which cannot take onBeforeCompile. Use MeshLambertMaterial or ShaderMaterial for own code.",
    "RAW_SHADER": "Use ShaderMaterial without glslVersion instead of RawShaderMaterial.",
    "ON_BEFORE_COMPILE": "onBeforeCompile of this material failed when it was called again.",
    "SECOND_UV": "Textures that use a second set of coordinates are not carried over.",
    "SHEARED": "Position, rotation and scale cannot say where this object stands. Put no uneven scale above a rotated object, or apply it to the geometry.",
    "INSTANCED_GEOMETRY": "InstancedBufferGeometry is not carried over; use InstancedMesh.",
    "BATCHED_MESH": "BatchedMesh is not carried over; use InstancedMesh or single meshes.",
    "TONE_MAPPING": "Set renderer.toneMapping to NoToneMapping and look at the page again.",
    "OVERRIDE_MATERIAL": "scene.overrideMaterial is not carried over.",
    "UNIFORM_CHANGES": "The value changes, but neither evenly with the time nor as the place of the camera.",
    "SHADER": "The code of the material is not carried over.",
}

# These stay behind without stopping the import; a person decides whether they matter.
NOTES = {
    "MAP_LEFT_OUT": "This map of a standard material stays behind.",
    "VERTEX_COLOR_LEFT_OUT": "The standard material of Unity shows no colors of single points.",
    "MORPHS_LEFT_OUT": "Shapes of morph targets stay behind.",
    "SKINNED_LEFT_OUT": "Characters with bones stay behind; bring them over as glTF or FBX. They are hidden in the pictures of the page too.",
    "POINTS_LEFT_OUT": "Points stay behind; use a particle system in Unity.",
    "LINES_LEFT_OUT": "Lines stay behind.",
    "SPRITES_LEFT_OUT": "Sprites, mostly labels, stay behind.",
    "LIGHT_LEFT_OUT": "This kind of light stays behind.",
    "LIGHT_PICTURE_LEFT_OUT": "The picture that this light throws stays behind.",
    "SHADOW_ONLY_ON_FLOORS": "The shadow of the sun is carried over as one picture for surfaces that look up; walls and small things take none.",
    "POST_PROCESSING_LEFT_OUT": "Post processing stays behind and is not in the pictures of the page.",
    "BACKGROUND_PICTURE_LEFT_OUT": "A picture as the background stays behind; use a sky mesh.",
    "ENVIRONMENT_LEFT_OUT": "scene.environment stays behind, standard materials look darker and duller.",
    "PART_OF_A_MESH": "The page draws only a part of this mesh (drawRange) and only that part is carried over. If the page leaves out what the camera does not see, switch that off before window.greaScene is set.",
    "MOVES_ON_THE_PAGE": "Moved by the code of the page; stands still in Unity.",
}
