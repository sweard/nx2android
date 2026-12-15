#version 450
// Same coordinates as blitdraw.frag. The push constant is uniform over the
// draw, so the sampled image index never needs non-uniform decoration.
layout(push_constant) uniform R { vec4 m; uint index; } r;
layout(set = 0, binding = 0) uniform sampler2D src[64];
layout(location = 0) out vec4 color;
void main() { color = textureLod(src[r.index], gl_FragCoord.xy * r.m.xy + r.m.zw, 0.0); }
