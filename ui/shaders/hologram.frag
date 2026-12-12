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
    vec4 uPrimaryColor;
    vec4 uSecondaryColor;
};

layout(binding = 1) uniform sampler2D source;

float glowLine(float d, float sharpness) {
    float x = d * sharpness;
    return 1.0 / (1.0 + x * x);
}

vec2 rot2(vec2 p, float a) {
    float c = cos(a);
    float s = sin(a);
    return vec2(c * p.x - s * p.y, s * p.x + c * p.y);
}

void main() {
    vec2 uv = qt_TexCoord0 - vec2(0.5);
    float dist = length(uv);
    if (dist > 0.495) {
        fragColor = vec4(0.0);
        return;
    }

    float lvl = clamp(uLevel, 0.0, 1.0);
    float speed = max(0.3, uRingSpeed);
    float t = uTime * speed;

    float isListening = step(0.5, uStateId) * step(uStateId, 1.5);
    float isThinking  = step(1.5, uStateId) * step(uStateId, 2.5);
    float isSpeaking  = step(2.5, uStateId);
    float isIdle      = 1.0 - max(isListening, max(isThinking, isSpeaking));

    // Gentle holographic breathing & speaking resonance on the skull
    float scale = 1.0
        + isIdle * (sin(t * 1.9) * 0.01)
        - isListening * (0.02 + 0.04 * lvl)
        + isThinking * (0.014 * sin(t * 7.5))
        + isSpeaking * (0.01 + 0.038 * lvl);

    vec2 baseSkullUv = (uv / scale) + vec2(0.5);

    // -----------------------------------------------------------------
    // Live Talking Jaw Animation (upper teeth end ~0.755, lower jaw 0.758..0.91)
    // -----------------------------------------------------------------
    float activeSpeech = smoothstep(0.012, 0.07, lvl);
    float jawOpen = isSpeaking * clamp(activeSpeech * (0.28 + lvl * 1.65), 0.0, 1.0);
    float jawXMask = 1.0 - smoothstep(0.072, 0.145, abs(baseSkullUv.x - 0.5));
    float jawYMask = smoothstep(0.744, 0.770, baseSkullUv.y) * (1.0 - smoothstep(0.895, 0.945, baseSkullUv.y));
    float jawDrop = 0.052 * jawOpen * jawXMask * jawYMask;

    // Sample lower jaw shifted downward when mouth opens
    vec2 skullUv = vec2(baseSkullUv.x, baseSkullUv.y - jawDrop);

    vec4 tex = vec4(0.0);
    if (skullUv.x >= 0.0 && skullUv.x <= 1.0 && skullUv.y >= 0.0 && skullUv.y <= 1.0) {
        tex = texture(source, skullUv);
    }

    // Hollow out the stretched seam between teeth and light it with vocal energy
    float mouthSplitY = 0.756 + 0.022 * jawOpen;
    float mouthHalfHeight = 0.006 + 0.026 * jawOpen;
    float mouthCavityMask = (1.0 - smoothstep(mouthHalfHeight * 0.45, mouthHalfHeight * 1.25, abs(baseSkullUv.y - mouthSplitY)))
                          * jawXMask * smoothstep(0.04, 0.22, jawOpen);

    float vocalHarmonic = 0.65 + 0.35 * sin((baseSkullUv.x - 0.5) * 85.0 + t * 24.0) * cos(t * 15.0);
    float vocalCore = glowLine(abs(baseSkullUv.y - mouthSplitY), 80.0) * jawXMask * jawOpen * vocalHarmonic;

    float scan = 0.93 + 0.07 * sin(qt_TexCoord0.y * 140.0 - t * 4.5);
    float lum = max(tex.r, max(tex.g, tex.b));
    float hot = smoothstep(0.68, 0.99, lum);

    vec3 col1 = uPrimaryColor.rgb;
    vec3 col2 = uSecondaryColor.rgb;
    float glow = max(0.45, uGlow) * (1.0 + 0.2 * isThinking * sin(t * 8.0) + 0.65 * lvl * (isSpeaking + 0.45 * isListening));

    vec3 tinted = mix(col1, col2, hot * 0.55) * lum * 1.12;
    tinted += vec3(1.0) * (hot * 0.45 * (1.0 + 0.75 * lvl));

    // Hollow dark interior cavity + blazing modulated vocal core inside open jaw
    tinted = mix(tinted, vec3(0.03, 0.0, 0.0), mouthCavityMask * 0.85);
    tinted += mix(col2, vec3(1.0), 0.55) * vocalCore * 2.15 * glow;

    // -----------------------------------------------------------------
    // Animated Inner Dark-Red Circle (r ~ 0.30..0.36) + Rotating Rings
    // -----------------------------------------------------------------
    float angle = atan(uv.y, uv.x);
    float spinBoost = 1.0 + 1.6 * isThinking + 0.85 * lvl;

    // 1) Rotating inner turbine / reactor ring + spiral energy wave inside the dark-red circle
    float innerCircleBand = smoothstep(0.265, 0.30, dist) * (1.0 - smoothstep(0.355, 0.385, dist));
    float innerSweep = pow(0.5 + 0.5 * sin(angle * 3.0 - t * 2.1 * spinBoost), 3.0);
    float innerNotches = 0.25 + 0.75 * smoothstep(0.3, 0.82, sin((angle + t * 0.95 * spinBoost) * 32.0));
    float innerSpiral = 0.5 + 0.5 * sin(angle * 6.0 + dist * 48.0 - t * 3.4 * spinBoost);
    float innerRingPulse = glowLine(abs(dist - 0.328), 90.0) * (0.35 + 0.95 * innerSweep) * innerNotches;
    float innerSwirlGlow = innerCircleBand * innerSpiral * (0.28 + 0.55 * lvl + 0.22 * isThinking);

    // 2) Rotating 3D tilted orbital energy rings
    vec2 r1Uv = rot2(uv, 0.44 + t * 0.52 * spinBoost);
    vec2 e1 = vec2(r1Uv.x * 0.86, r1Uv.y * 2.25);
    float a1 = atan(e1.y, e1.x);
    float arc1 = 0.25 + 0.75 * pow(0.5 + 0.5 * sin(a1 * 2.0 - t * 2.6 * spinBoost), 2.0);
    float ring1 = glowLine(abs(length(e1) - 0.375), 110.0) * arc1;

    vec2 r2Uv = rot2(uv, -0.44 - t * 0.44 * spinBoost);
    vec2 e2 = vec2(r2Uv.x * 0.86, r2Uv.y * 2.25);
    float a2 = atan(e2.y, e2.x);
    float arc2 = 0.25 + 0.75 * pow(0.5 + 0.5 * cos(a2 * 2.0 + t * 2.2 * spinBoost), 2.0);
    float ring2 = glowLine(abs(length(e2) - 0.382), 110.0) * arc2;

    // 3) Counter-rotating outer precision tick & segmented energy ring
    float ticks = 0.3 + 0.7 * smoothstep(0.25, 0.8, sin((angle + t * 0.65 * spinBoost) * 44.0));
    float segMask = 0.35 + 0.65 * smoothstep(-0.1, 0.3, sin((angle - t * 0.9 * spinBoost) * 3.0));
    float wave = sin(angle * 12.0 + t * 5.0) * (0.003 + 0.015 * lvl);
    float outerRing = glowLine(abs(dist - (0.435 + wave)), 125.0) * ticks * segMask * (0.65 + 0.75 * lvl + 0.25 * isThinking);

    vec3 ringRgb = mix(col1, col2, 0.45 * innerSweep) * (innerRingPulse + innerSwirlGlow) * glow;
    ringRgb += mix(col1, col2, 0.35) * (ring1 + ring2) * (0.75 + 0.55 * lvl) * glow;
    ringRgb += col1 * outerRing * glow;

    // Keep central skull crisp while animated inner circle & orbital rings spin smoothly around it
    float skullFrontMask = smoothstep(0.15, 0.55, tex.a) * (1.0 - smoothstep(0.25, 0.36, dist));
    vec3 finalRgb = (tinted * scan * glow) + ringRgb * (1.0 - 0.72 * skullFrontMask);
    float edgeMask = 1.0 - smoothstep(0.455, 0.495, dist);
    float finalAlpha = clamp(
        (max(tex.a, mouthCavityMask * 0.85) + vocalCore * 0.8 + innerRingPulse * 0.7 + innerSwirlGlow * 0.5 + (ring1 + ring2) * 0.65 + outerRing * 0.75)
        * edgeMask * qt_Opacity,
        0.0,
        1.0
    );

    fragColor = vec4(finalRgb * edgeMask * qt_Opacity, finalAlpha);
}
