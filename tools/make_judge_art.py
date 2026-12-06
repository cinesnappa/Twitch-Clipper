"""Draws the JUDGE.EXE robot judge (mouth closed / open) as PNGs.

Run once (needs rsvg-convert):  python tools/make_judge_art.py
Writes assets/judge/judge_closed.png and assets/judge/judge_open.png (400x500).
"""
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "judge"

CURLS_LEFT = [(92, 120), (78, 160), (72, 202), (76, 244), (86, 284)]
CURLS_RIGHT = [(400 - x, y) for x, y in CURLS_LEFT]


def curls(points, r=24):
    return "".join(
        f'<circle cx="{x}" cy="{y}" r="{r}" fill="#f4f1ea" stroke="#b9b2a3" stroke-width="4"/>'
        f'<circle cx="{x-6}" cy="{y-6}" r="{r*0.45:.0f}" fill="none" stroke="#d6d0c2" stroke-width="3"/>'
        for x, y in points
    )


def svg(mouth_open: bool) -> str:
    if mouth_open:
        mouth = (
            '<rect x="162" y="226" width="76" height="34" rx="10" fill="#063b45"/>'
            '<rect x="170" y="232" width="8" height="22" rx="3" fill="#36f1ff"/>'
            '<rect x="184" y="228" width="8" height="30" rx="3" fill="#36f1ff"/>'
            '<rect x="198" y="234" width="8" height="18" rx="3" fill="#36f1ff"/>'
            '<rect x="212" y="229" width="8" height="28" rx="3" fill="#36f1ff"/>'
            '<rect x="226" y="235" width="8" height="16" rx="3" fill="#36f1ff"/>'
        )
    else:
        mouth = '<rect x="166" y="240" width="68" height="8" rx="4" fill="#36f1ff"/>'
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="400" height="500" viewBox="0 0 400 500">
  <defs>
    <linearGradient id="metal" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#d7dde5"/><stop offset="1" stop-color="#8a96a6"/>
    </linearGradient>
    <linearGradient id="robe" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#26262e"/><stop offset="1" stop-color="#0b0b0f"/>
    </linearGradient>
    <filter id="glow" x="-50%" y="-50%" width="200%" height="200%">
      <feGaussianBlur stdDeviation="4" result="b"/>
      <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>
    </filter>
  </defs>
  <!-- robe -->
  <path d="M60 500 L92 352 Q200 318 308 352 L340 500 Z" fill="url(#robe)" stroke="#000" stroke-width="5"/>
  <path d="M200 340 L200 500" stroke="#3a3a46" stroke-width="4"/>
  <!-- jabot -->
  <path d="M168 336 L232 336 L214 402 L186 402 Z" fill="#f4f1ea" stroke="#b9b2a3" stroke-width="4"/>
  <path d="M176 402 L224 402 L200 432 Z" fill="#f4f1ea" stroke="#b9b2a3" stroke-width="4"/>
  <!-- neck -->
  <rect x="176" y="300" width="48" height="40" fill="#6b7685" stroke="#2c323b" stroke-width="5"/>
  <!-- antenna -->
  <line x1="200" y1="62" x2="200" y2="24" stroke="#2c323b" stroke-width="7"/>
  <circle cx="200" cy="20" r="13" fill="#ff3b3b" stroke="#2c323b" stroke-width="4" filter="url(#glow)"/>
  <!-- wig back curls -->
  {curls(CURLS_LEFT)}{curls(CURLS_RIGHT)}
  <!-- head -->
  <rect x="104" y="60" width="192" height="246" rx="46" fill="url(#metal)" stroke="#2c323b" stroke-width="6"/>
  <!-- wig top -->
  <path d="M104 132 Q104 50 200 48 Q296 50 296 132 Q270 100 200 98 Q130 100 104 132 Z" fill="#f4f1ea" stroke="#b9b2a3" stroke-width="4"/>
  <circle cx="140" cy="82" r="20" fill="#f4f1ea" stroke="#b9b2a3" stroke-width="4"/>
  <circle cx="200" cy="66" r="22" fill="#f4f1ea" stroke="#b9b2a3" stroke-width="4"/>
  <circle cx="260" cy="82" r="20" fill="#f4f1ea" stroke="#b9b2a3" stroke-width="4"/>
  <!-- visor -->
  <rect x="128" y="134" width="144" height="140" rx="26" fill="#0d1420" stroke="#2c323b" stroke-width="5"/>
  <!-- eyes (stern) -->
  <g filter="url(#glow)">
    <rect x="148" y="172" width="38" height="20" rx="6" fill="#36f1ff"/>
    <rect x="214" y="172" width="38" height="20" rx="6" fill="#36f1ff"/>
    <path d="M144 160 L190 170" stroke="#36f1ff" stroke-width="6" stroke-linecap="round"/>
    <path d="M256 160 L210 170" stroke="#36f1ff" stroke-width="6" stroke-linecap="round"/>
    {mouth}
  </g>
  <!-- bolts -->
  <circle cx="122" cy="290" r="6" fill="#56606e"/><circle cx="278" cy="290" r="6" fill="#56606e"/>
  <!-- gavel -->
  <g transform="rotate(-28 330 330)">
    <rect x="322" y="300" width="14" height="150" rx="6" fill="#8b5a2b" stroke="#3b2410" stroke-width="4"/>
    <rect x="282" y="262" width="96" height="46" rx="12" fill="#a0672f" stroke="#3b2410" stroke-width="5"/>
    <rect x="282" y="274" width="96" height="8" fill="#e0b45a"/>
  </g>
  <!-- name plate -->
  <rect x="122" y="452" width="156" height="38" rx="8" fill="#e0b45a" stroke="#3b2410" stroke-width="4"/>
  <text x="200" y="480" font-family="DejaVu Sans Mono, monospace" font-weight="bold" font-size="24" text-anchor="middle" fill="#1b1206">JUDGE.EXE</text>
</svg>"""


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for name, open_ in (("judge_closed", False), ("judge_open", True)):
        svg_path = OUT / f"{name}.svg"
        svg_path.write_text(svg(open_))
        subprocess.run(["rsvg-convert", "-o", str(OUT / f"{name}.png"), str(svg_path)], check=True)
        svg_path.unlink()
    print("wrote", OUT)


if __name__ == "__main__":
    main()
