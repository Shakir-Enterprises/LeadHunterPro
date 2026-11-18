import { useState } from "react";
import { useNavigate } from "react-router-dom";
import type { LeadSummary } from "../types";
import { LeadsTrend, RecommendationDonut, ScoreHistogram, TopSources } from "./DashboardCharts";
import { SectionHeading } from "./WorkspaceUi";

const RANGES = [{ id: "7d", label: "7 days", days: 7 }, { id: "30d", label: "30 days", days: 30 }, { id: "all", label: "All time", days: 0 }];
export default function DashboardInsights({ leads }: { leads: LeadSummary[] }) {
  const [range, setRange] = useState("30d");
  const navigate = useNavigate();
  return <div className="desk-insights-grid"><section className="desk-chart"><SectionHeading title="Research activity" subtitle="Saved records by research date."><div className="segmented-control" aria-label="Research activity period">{RANGES.map(item => <button key={item.id} type="button" aria-pressed={range === item.id} onClick={() => setRange(item.id)}>{item.label}</button>)}</div></SectionHeading><LeadsTrend leads={leads} days={RANGES.find(item => item.id === range)?.days ?? 30} /></section><section className="desk-chart"><SectionHeading title="Research recommendations" subtitle="Your loaded collection by next action." /><RecommendationDonut leads={leads} /></section><section className="desk-chart"><SectionHeading title="Fit across your collection" subtitle="Scores from saved company research." /><ScoreHistogram leads={leads} /></section><section className="desk-chart"><SectionHeading title="Where prospects came from" subtitle="Choose a source to explore its records." /><TopSources leads={leads} onPick={source => navigate(`/leads?folder=*&source=${encodeURIComponent(source)}`)} /></section></div>;
}
