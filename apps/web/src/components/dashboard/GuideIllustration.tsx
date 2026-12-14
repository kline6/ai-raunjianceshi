import { useId } from "react";

/** Decorative glass-key artwork for the onboarding panel. */
export default function GuideIllustration() {
  const prefix = "divine-guide-" + useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const paint = (name: string) => "url(#" + prefix + "-" + name + ")";
  const id = (name: string) => prefix + "-" + name;

  return (
    <svg
      viewBox="0 0 196 166"
      className="block h-full w-full select-none"
      aria-hidden="true"
      focusable="false"
      fill="none"
    >
      <defs>
        <radialGradient id={id("shadow")}>
          <stop stopColor="#5843e0" stopOpacity=".37" />
          <stop offset=".65" stopColor="#7869ee" stopOpacity=".18" />
          <stop offset="1" stopColor="#a79bff" stopOpacity="0" />
        </radialGradient>
        <linearGradient id={id("lower")} x1="22" y1="120" x2="179" y2="153" gradientUnits="userSpaceOnUse">
          <stop stopColor="#9182f8" stopOpacity=".18" />
          <stop offset=".48" stopColor="#aa9cff" stopOpacity=".62" />
          <stop offset="1" stopColor="#e2dfff" stopOpacity=".38" />
        </linearGradient>
        <linearGradient id={id("lower-top")} x1="39" y1="103" x2="158" y2="145" gradientUnits="userSpaceOnUse">
          <stop stopColor="#f3f0ff" />
          <stop offset=".55" stopColor="#c7bdff" stopOpacity=".82" />
          <stop offset="1" stopColor="#f8f5ff" stopOpacity=".91" />
        </linearGradient>
        <linearGradient id={id("upper")} x1="45" y1="99" x2="164" y2="138" gradientUnits="userSpaceOnUse">
          <stop stopColor="#b8acf9" stopOpacity=".65" />
          <stop offset=".52" stopColor="#8270f3" stopOpacity=".78" />
          <stop offset="1" stopColor="#e2c4ff" stopOpacity=".60" />
        </linearGradient>
        <linearGradient id={id("upper-top")} x1="48" y1="86" x2="147" y2="133" gradientUnits="userSpaceOnUse">
          <stop stopColor="#fdfcff" stopOpacity=".95" />
          <stop offset=".49" stopColor="#c2b5ff" stopOpacity=".94" />
          <stop offset="1" stopColor="#f3d9fc" stopOpacity=".86" />
        </linearGradient>
        <linearGradient id={id("glass")} x1="1" y1="8" x2="79" y2="82" gradientUnits="userSpaceOnUse">
          <stop stopColor="#f3eeff" stopOpacity=".93" />
          <stop offset=".45" stopColor="#c4b6ff" stopOpacity=".57" />
          <stop offset=".75" stopColor="#e6dcff" stopOpacity=".48" />
          <stop offset="1" stopColor="#fcf7ff" stopOpacity=".91" />
        </linearGradient>
        <linearGradient id={id("edge")} x1="0" y1="0" x2="74" y2="90" gradientUnits="userSpaceOnUse">
          <stop stopColor="white" stopOpacity=".94" />
          <stop offset=".5" stopColor="white" stopOpacity=".34" />
          <stop offset="1" stopColor="#f4edff" stopOpacity=".96" />
        </linearGradient>
        <linearGradient id={id("key")} x1="96" y1="84" x2="149" y2="37" gradientUnits="userSpaceOnUse">
          <stop stopColor="#a48fff" />
          <stop offset="1" stopColor="#7863ff" />
        </linearGradient>
      </defs>

      <ellipse cx="103" cy="139" rx="93" ry="23" fill={paint("shadow")} />
      <path
        d="M25 112 98 88Q105 86 112 89L179 116Q185 118 185 123V132Q184 135 180 136L107 160Q101 162 94 159L24 133Q18 130 18 125v-6q0-5 7-7Z"
        fill={paint("lower")}
      />
      <path
        d="M25 111 98 88q7-2 14 1l67 26q7 3 1 7l-73 24q-7 2-13 0l-70-27q-9-4 1-8Z"
        fill={paint("lower-top")}
        stroke="#f5f1ff"
        strokeOpacity=".8"
      />
      <path d="m103 146 76-24v8l-75 25Z" fill="#a99bfc" opacity=".25" />

      <path
        d="M43 97 98 76q7-3 14 0l56 21q5 2 5 7v12q0 3-6 5l-58 21q-6 2-12 0l-55-21q-6-2-6-6v-12q0-4 7-6Z"
        fill={paint("upper")}
      />
      <path
        d="m43 96 55-21q7-2 14 1l56 21q7 3 0 6l-59 22q-6 2-12 0l-56-22q-7-3 2-7Z"
        fill={paint("upper-top")}
        stroke="#faf6ff"
        strokeOpacity=".9"
      />
      <path d="m103 126 62-22v13l-61 23Z" fill="#d5c9ff" opacity=".52" />
      <ellipse cx="110" cy="107" rx="43" ry="13" fill={paint("shadow")} opacity=".57" />

      <g transform="matrix(1 -.4 0 1 68 47)">
        <rect x="-6" y="-1" width="81" height="86" rx="14" fill="#b4a4fb" fillOpacity=".64" />
        <rect x="-5" y="0" width="75" height="85" rx="13" stroke="#efebff" strokeOpacity=".75" />
        <rect x="0" y="0" width="80" height="86" rx="13" fill={paint("glass")} stroke={paint("edge")} strokeWidth="1.15" />
        <path d="M6 19v-5a8 8 0 0 1 8-8h20M75 69v6a5 5 0 0 1-5 5H52" stroke="#fff" strokeOpacity=".68" strokeWidth="1.35" strokeLinecap="round" />
        <path d="M8 73c18-13 37-24 62-29v31a6 6 0 0 1-6 6H14a6 6 0 0 1-6-8Z" fill="#fff" fillOpacity=".19" />
      </g>
      <path d="m94 94 29-30m-25 25 7 7m-1-14 6 6" stroke={paint("key")} strokeWidth="8.2" strokeLinecap="round" strokeLinejoin="round" />
      <ellipse cx="131" cy="55" rx="10.5" ry="11.4" transform="rotate(43 131 55)" stroke={paint("key")} strokeWidth="8.6" />
      <path d="M177 125h.1M28 121h.1M146 23h.1" stroke="#fff" strokeWidth="2.5" strokeLinecap="round" opacity=".8" />
    </svg>
  );
}
