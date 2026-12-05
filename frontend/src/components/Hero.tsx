// The final resolution hero card (exchange / refund / not found / escalated).
// Author: Kritarth Keshari
import type { HeroState } from "../types";
import { HERO_META } from "../icons";

export default function Hero({ hero }: { hero: HeroState }) {
  const meta = HERO_META[hero.resolution];
  const { Icon } = meta;
  return (
    <div className={"hero " + hero.resolution}>
      <div className="hero-top">
        <div className="hero-ico">
          <Icon size={24} />
        </div>
        <div>
          <div className="hero-badge">{meta.badge}</div>
          <div className="hero-title">{meta.title}</div>
        </div>
      </div>
      <div className="hero-body">
        <div className="hero-text">{hero.text}</div>
        {hero.stats.length > 0 && (
          <div className="hero-stats">
            {hero.stats.map((s) => (
              <div className="stat" key={s.label}>
                <div className="lbl">{s.label}</div>
                <div className="val">{s.value}</div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
