#version 440

layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    float uTime;
    float uLevel;
    float uStateId;       // 0.0=idle, 1.0=listening, 2.0=thinking, 3.0=speaking
    float uGlow;
    float uRingSpeed;
    float uCoreStyle;     // 0.0=cognitive_arc, 1.0=quantum_hex, 2.0=overdrive_gear
    vec4 uPrimaryColor;
    vec4 uSecondaryColor;
};

// Fast inverse-quadratic falloff (much cheaper on GPU than exp())
float glowLine(float d, float sharpness) {
    float x = d * sharpness;
    return 1.0 / (1.0 + x * x);
}

void main() {
    vec2 uv = qt_TexCoord0 - vec2(0.5);
    float dist = length(uv);

    // Early discard outside circle to skip outer corner pixels
    if (dist > 0.495) {
        fragColor = vec4(0.0);
        return;
    }

    float angle = atan(uv.y, uv.x);
    float lvl = clamp(uLevel, 0.0, 1.0);
    float speed = max(0.2, uRingSpeed);
    float t = uTime * speed;

    float isListening = step(0.5, uStateId) * step(uStateId, 1.5);
    float isThinking  = step(1.5, uStateId) * step(uStateId, 2.5);
    float isSpeaking  = step(2.5, uStateId);
    float isIdle      = 1.0 - max(isListening, max(isThinking, isSpeaking));

    float radiusScale = 1.0
        + isIdle * (sin(t * 2.0) * 0.01)
        - isListening * (0.03 + 0.06 * lvl)
        + isThinking * (0.018 * sin(t * 7.0))
        + isSpeaking * (0.02 + 0.105 * lvl);

    float r = dist / max(0.6, radiusScale);

    // Fast trigonometric neural lattice inside core sphere (zero hash/texture lookups)
    float sphereMask = 1.0 - smoothstep(0.17, 0.22, r);
    float lattice = 0.0;
    if (sphereMask > 0.01) {
        float w1 = sin(uv.x * 46.0 + t * 1.4 + sin(uv.y * 28.0 - t));
        float w2 = cos(uv.y * 44.0 - t * 1.2 + cos(uv.x * 26.0 + t));
        lattice = smoothstep(0.55, 0.98, abs(w1 * w2)) * sphereMask;
    }

    float coreFill = glowLine(r, 7.5) * (0.5 + 0.35 * lvl);
    float innerRim = glowLine(abs(r - 0.215), 110.0) * (0.95 + 0.65 * lvl);

    float isQuantum   = step(0.5, uCoreStyle) * step(uCoreStyle, 1.5);
    float isOverdrive = step(1.5, uCoreStyle);
    float isCognitive = 1.0 - max(isQuantum, isOverdrive);

    // 1) Cognitive Arc segmented rotating brackets
    float segA = 0.35 + 0.65 * smoothstep(-0.15, 0.2, sin((angle + t * 0.7) * 4.0));
    float segB = 0.25 + 0.75 * smoothstep(0.05, 0.35, cos((angle - t * 0.95) * 6.0));
    float arc1 = glowLine(abs(r - 0.275), 130.0) * segA;
    float arc2 = glowLine(abs(r - 0.335), 140.0) * segB;

    // 2) Quantum Orbital ellipses
    float orb1 = glowLine(abs(length(vec2(uv.x * 0.88, uv.y * 1.45)) - 0.25), 90.0);
    float orb2 = glowLine(abs(length(vec2(uv.x * 1.45, uv.y * 0.88)) - 0.25), 90.0);
    float quantumRings = (orb1 + orb2) * 0.6;

    // 3) Overdrive Gear teeth ring
    float tooth = 0.015 * smoothstep(0.0, 0.35, sin((angle + t * 0.85) * 12.0));
    float gearRing = glowLine(abs(r - (0.268 + tooth)), 135.0) * 1.1;

    // Precision tick compass & reactive outer waveform ring
    float ticks = 0.35 + 0.65 * smoothstep(0.3, 0.8, sin((angle - t * 0.25) * 56.0));
    float tickRing = glowLine(abs(r - 0.385), 160.0) * ticks * (0.45 + 0.55 * lvl);

    float waveMod = sin(angle * (12.0 + 6.0 * isSpeaking) + t * 4.5) * (0.004 + 0.025 * lvl * (isSpeaking + 0.5 * isListening));
    float outerWave = glowLine(abs(r - (0.425 + waveMod)), 125.0) * (0.35 + 0.85 * lvl + 0.25 * isThinking);

    // Crosshair axes + warm side flare
    float hAxis = glowLine(abs(uv.y), 240.0) * smoothstep(0.19, 0.24, abs(uv.x)) * (1.0 - smoothstep(0.43, 0.48, abs(uv.x)));
    float vAxis = glowLine(abs(uv.x), 240.0) * smoothstep(0.22, 0.28, abs(uv.y)) * (1.0 - smoothstep(0.42, 0.47, abs(uv.y)));
    float sideFlare = glowLine(length(vec2(abs(uv.x) - 0.28, uv.y)), 20.0);

    vec3 col1 = uPrimaryColor.rgb;
    vec3 col2 = uSecondaryColor.rgb;
    float glow = max(0.3, uGlow) * (1.0 + 0.18 * isThinking * sin(t * 8.0) + 0.5 * lvl * (isSpeaking + 0.4 * isListening));

    vec3 color = col1 * (coreFill + tickRing + (hAxis + vAxis) * 0.75) * glow;
    color += mix(col1, vec3(0.88, 0.98, 1.0), 0.35) * (innerRim + lattice * 0.5) * glow;
    color += col1 * (isCognitive * (arc1 + arc2 * 0.85)) * glow;
    color += mix(col1, col2, 0.25) * (isQuantum * (quantumRings + arc1 * 0.65)) * glow;
    color += mix(col1, col2, 0.45) * (isOverdrive * (gearRing + arc2 * 0.65)) * glow;
    color += mix(col1, col2, 0.35 * lvl) * outerWave * glow;
    color += col2 * sideFlare * (0.65 + 0.5 * lvl) * glow;

    float edgeMask = 1.0 - smoothstep(0.445, 0.495, dist);
    float energy = clamp(coreFill + innerRim + lattice * 0.35 + arc1 + arc2 + tickRing + outerWave + sideFlare * 0.55, 0.0, 1.0);
    float alpha = clamp(energy * edgeMask * qt_Opacity, 0.0, 1.0);

    fragColor = vec4(color * edgeMask * qt_Opacity, alpha);
}
