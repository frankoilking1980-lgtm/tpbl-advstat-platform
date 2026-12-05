'use client';

import React, { useState, useMemo, useEffect, useRef, Suspense } from 'react';
import useSWR from 'swr';
import { useSearchParams } from 'next/navigation';
import { useStage } from '@/context/StageContext';
import { fetcher } from '@/lib/api';
import { PlayerPortrait } from '@/components/PlayerPortrait';
import PlayerSituationsTab, { PlayerSituationsData, SituationalPRBadges } from './PlayerSituationsTab';
import PlayerSituationsLeaderboard, { LeaderboardMetric } from './PlayerSituationsLeaderboard';
import PlayerCompareShareCardModal from '@/components/PlayerCompareShareCardModal';
import PlayerSingleShareCardModal from '@/components/PlayerSingleShareCardModal';
import StatTooltip from '@/components/StatTooltip';
import CopyDeepLinkButton from '@/components/CopyDeepLinkButton';
import {
  Users,
  Swords,
  Trophy,
  Shield,
  Target,
  Flame,
  Award,
  Zap,
  ChevronDown,
  ChevronUp,
} from 'lucide-react';

interface ArchetypeBadge {
  id: string;
  name: string;
  enName: string;
  desc: string;
  bgClass: string;
  borderClass: string;
  textClass: string;
}

function determinePlayerArchetypes(playerInfo?: PlayerInfo, situationsData?: PlayerSituationsData): ArchetypeBadge[] {
  if (!playerInfo) return [];

  const badges: ArchetypeBadge[] = [];

  const usg = Number(playerInfo.usg_pct || 0);
  const apg = Number(playerInfo.apg || 0);
  const rpg = Number(playerInfo.rpg || 0);
  const bpg = Number(playerInfo.bpg || 0);
  const spg = Number(playerInfo.spg || 0);
  const ts = Number(playerInfo.ts_pct || 0);

  const q4Data = situationsData?.q4_crunch_time || (situationsData as any)?.q4;
  const q4Ppg = Number(q4Data?.q4_ppg || q4Data?.ppg || 0);
  const q4Ts = Number(q4Data?.q4_ts_pct || q4Data?.ts_pct || 0);
  const fbData = situationsData?.tactical_situations?.fast_break || (situationsData as any)?.fast_break;
  const fbPpg = Number(fbData?.ppg || 0);

  // 1. 持球大核 (Helio-Creator)
  if (usg >= 27.0 && apg >= 4.0) {
    badges.push({
      id: 'HelioCreator',
      name: '持球大核',
      enName: 'Helio-Creator',
      desc: '戰術發動機，具備極高球權主導率與擋拆分球視野',
      bgClass: 'bg-gradient-to-r from-orange-500/20 to-red-500/20',
      borderClass: 'border-orange-500/50',
      textClass: 'text-orange-300',
    });
  }

  // 2. 末節終結者 (Clutch Closer)
  if (q4Ppg >= 5.0 || (q4Ppg >= 4.2 && q4Ts >= 55.0)) {
    badges.push({
      id: 'ClutchCloser',
      name: '末節終結者',
      enName: 'Clutch Closer',
      desc: '關鍵第四節攻堅核心，讀秒階段具備強大硬解把握度',
      bgClass: 'bg-gradient-to-r from-purple-500/20 to-pink-500/20',
      borderClass: 'border-purple-500/50',
      textClass: 'text-purple-300',
    });
  }

  // 3. 快攻推進尖兵 (Transition Finisher)
  if (fbPpg >= 3.8) {
    badges.push({
      id: 'TransitionFinisher',
      name: '快攻尖兵',
      enName: 'Transition Finisher',
      desc: '轉換進攻推動箭頭，第一時間反擊偷跑與切入衝筐極具威脅',
      bgClass: 'bg-gradient-to-r from-cyan-500/20 to-emerald-500/20',
      borderClass: 'border-cyan-500/50',
      textClass: 'text-cyan-300',
    });
  }

  // 4. 禁區護框錨點 (Rim Protector)
  if (rpg >= 8.5 && (bpg >= 0.8 || playerInfo.position?.includes('C'))) {
    badges.push({
      id: 'RimAnchor',
      name: '禁區錨點',
      enName: 'Rim Anchor',
      desc: '油漆區屏障與籃板保障，掌控禁區制空權與護框干擾',
      bgClass: 'bg-gradient-to-r from-amber-500/20 to-yellow-500/20',
      borderClass: 'border-amber-500/50',
      textClass: 'text-amber-300',
    });
  }

  // 5. 外線空間砲塔 (Floor Spacer)
  if (playerInfo.position?.includes('G') && ts >= 55.0 && usg < 23.0) {
    badges.push({
      id: 'PerimeterSniper',
      name: '空間砲塔',
      enName: 'Floor Spacer',
      desc: '外線定點高威脅牽制點，無球跑動為持球隊友拉開半場空間',
      bgClass: 'bg-gradient-to-r from-sky-500/20 to-blue-500/20',
      borderClass: 'border-sky-500/50',
      textClass: 'text-sky-300',
    });
  }

  // 6. 側翼防守大閘 (Two-Way Stopper)
  if (spg >= 1.5) {
    badges.push({
      id: 'TwoWayStopper',
      name: '側翼大閘',
      enName: 'Perimeter Stopper',
      desc: '外圍第一線纏鬥鎖匠，擅長破壞傳球路徑並迫使對手失誤',
      bgClass: 'bg-gradient-to-r from-emerald-500/20 to-teal-500/20',
      borderClass: 'border-emerald-500/50',
      textClass: 'text-emerald-300',
    });
  }

  if (badges.length === 0) {
    badges.push({
      id: 'SystemRotational',
      name: '體系核心',
      enName: 'System Rotational',
      desc: '穩定銜接團隊攻防節奏，恪守體系戰術紀律之全能拼圖',
      bgClass: 'bg-slate-800/40',
      borderClass: 'border-slate-700',
      textClass: 'text-slate-300',
    });
  }

  return badges.slice(0, 2);
}

interface PlayerInfo {
  player_name: string;
  team_name: string;
  jersey_number?: string;
  identity: string;
  identity_group?: 'local' | 'import';
  position: string;
  games_played: number;
  mpg: number;
  ppg: number;
  rpg: number;
  apg: number;
  spg: number;
  bpg: number;
  tpg?: number;
  tov?: number;
  topg?: number;
  plus_minus: number;
  usg_pct: number;
  ts_pct: number;
  efg_pct: number;
  gmsc: number;
  quadrant: string;
  quadrant_label: string;
  shot_chart_desc?: string;
  season_notes?: string;
}

interface PlayerCardResponse {
  player_info: PlayerInfo;
  clutch_profile?: {
    q4_stats: {
      title: string;
      ppg: number;
      ts_pct: number;
      usg_pct: number;
      reb: number;
      ast: number;
      summary: string;
    };
    clutch_stats: {
      title: string;
      ppg_5min: number;
      ts_pct: number;
      usg_pct: number;
      ft_pct: number;
      tov_pct: number;
      tag: string;
      description: string;
      ts_diff: number;
    };
  };
  radar: {
    scoring: number;
    shooting: number;
    playmaking: number;
    rebounding: number;
    defense: number;
    efficiency: number;
  };
}

interface PRBadgeDetail {
  val: number;
  pr: number;
}

interface PRPlayerItem {
  rank: number;
  id: number;
  name: string;
  team_name: string;
  jersey_number?: string;
  position: string;
  identity: string;
  games_played: number;
  mpg: number;
  badges: {
    [key: string]: PRBadgeDetail;
  };
}

interface PRStatsResponse {
  meta?: {
    stage: string;
    min_mpg: number;
    total_qualified: number;
  };
  players?: { [name: string]: PRPlayerItem };
  rankings?: PRPlayerItem[];
}

interface SituationsResponse {
  meta?: {
    season: string;
    total_games: number;
  };
  players?: { [name: string]: PlayerSituationsData };
}

const STAGES = [
  '2026-2027 熱身賽',
  '2026-2027 例行賽',
  '2025-2026 冠軍賽',
  '2025-2026 季後賽',
  '2025-2026 季後挑戰賽',
  '2025-2026 例行賽',
  '2024-2025 冠軍賽',
  '2024-2025 例行賽',
];

const safeNum = (val: unknown, fallback = 0): number => {
  const n = typeof val === 'number' ? val : Number(val);
  return Number.isFinite(n) ? n : fallback;
};

const formatPct100 = (val: unknown): string => {
  if (val === undefined || val === null) return '-';
  const n = Number(val);
  if (!Number.isFinite(n)) return '-';
  const scaled = n > 0 && n <= 1.0 ? n * 100 : n;
  return `${scaled.toFixed(1)}%`;
};

const clampRadarScore = (val: unknown, fallback = 0): number => {
  const n = typeof val === 'number' ? val : Number(val);
  if (!Number.isFinite(n)) return fallback;
  return Math.max(0, Math.min(100, n));
};

const normalizeStageParam = (raw: string | null): string | null => {
  if (!raw) return null;
  const normalized = raw.trim().replace('季前熱身賽', '熱身賽');
  return STAGES.includes(normalized) ? normalized : null;
};

const STAGE_TO_PBP_KEY: Record<string, string> = {
  '2026-2027 例行賽': 'season2026',
  '2026-2027 熱身賽': 'preseason2026',
  '2025-2026 冠軍賽': 'final20252026',
  '2025-2026 季後賽': 'playoff2025',
  '2025-2026 季後挑戰賽': 'playin2025',
  '2025-2026 例行賽': 'season2025',
  '2024-2025 例行賽': 'season2024',
};

const getPbpStageUrl = (stage: string, cacheBuster: number): string | null => {
  const key = STAGE_TO_PBP_KEY[stage];
  return key ? `/pbp/${key}.json?v=${cacheBuster}` : null;
};

const staticJsonFetcher = async (url: string) => {
  const res = await fetch(url, { cache: 'no-store' });
  if (!res.ok) throw new Error(`載入失敗: ${res.status}`);
  return res.json();
};

type PRPoolMode = 'all' | 'local' | 'import' | 'G' | 'F' | 'C';

const PR_POOL_PREFIX_MAP: Record<PRPoolMode, string> = {
  all: '聯盟',
  local: '本土',
  import: '洋將',
  G: '後衛',
  F: '鋒線',
  C: '中鋒',
};

const PR_POOL_DISPLAY_MAP: Record<PRPoolMode, string> = {
  all: '全聯盟',
  local: '僅本土',
  import: '僅洋將',
  G: '後衛組 (G)',
  F: '鋒線組 (F)',
  C: '中鋒組 (C)',
};

const isImportIdentity = (identity?: string, identityGroup?: string): boolean => {
  if (identityGroup === 'import') return true;
  if (identityGroup === 'local') return false;
  const ident = (identity || '').trim();
  return ident.includes('洋將') || ident.includes('外籍生') || ident.includes('歸化');
};

const matchesPositionPool = (position: string | undefined, mode: PRPoolMode): boolean => {
  const pos = (position || '').toUpperCase();
  if (mode === 'G') return pos.includes('G');
  if (mode === 'F') return pos.includes('F');
  if (mode === 'C') return pos.includes('C');
  return true;
};

const matchesPoolMode = (
  p: { identity?: string; identity_group?: string; position?: string },
  mode: PRPoolMode
): boolean => {
  if (mode === 'local') return !isImportIdentity(p.identity, p.identity_group);
  if (mode === 'import') return isImportIdentity(p.identity, p.identity_group);
  if (mode === 'G' || mode === 'F' || mode === 'C') return matchesPositionPool(p.position, mode);
  return true;
};

const normalizePctVal = (val: unknown): number => {
  const n = Number(val ?? 0);
  if (!Number.isFinite(n)) return 0;
  return n > 0 && n <= 1.0 ? n * 100 : n;
};

const getQualifiedCohortPool = (
  list: PlayerInfo[] | undefined,
  poolMode: PRPoolMode
): PlayerInfo[] => {
  if (!list || list.length === 0) return [];

  const teamMaxGp: Record<string, number> = {};
  for (const p of list) {
    const t = p.team_name || '';
    const gp = Number(p.games_played || 0);
    if (t && gp > (teamMaxGp[t] ?? 0)) {
      teamMaxGp[t] = gp;
    }
  }

  const byIdentity = list.filter((p) => matchesPoolMode(p, poolMode));

  const qualified = byIdentity.filter((p) => {
    const gp = Number(p.games_played || 0);
    const mpg = Number(p.mpg || 0);
    if (mpg < 8.0 || gp <= 0) return false;
    const teamTotal = teamMaxGp[p.team_name || ''] || gp;
    if (teamTotal <= 2) return gp >= 1;
    if (teamTotal <= 5) return gp >= 2;
    return gp >= Math.max(3, Math.round(teamTotal * 0.4));
  });

  if (qualified.length > 0) return qualified;
  return byIdentity.filter((p) => Number(p.games_played || 0) > 0);
};

const computeCohortPR = (
  targetVal: number | undefined,
  pool: PlayerInfo[],
  getter: (p: PlayerInfo) => number,
  lowerIsBetter = false
): number | undefined => {
  if (targetVal === undefined || !Number.isFinite(targetVal) || pool.length === 0) {
    return undefined;
  }
  if (pool.length === 1) {
    return 50;
  }
  let worse = 0;
  let equal = 0;
  let validCount = 0;
  for (const p of pool) {
    const v = getter(p);
    if (!Number.isFinite(v)) continue;
    validCount += 1;
    if (v === targetVal) {
      equal += 1;
    } else if (lowerIsBetter ? v > targetVal : v < targetVal) {
      worse += 1;
    }
  }
  if (validCount <= 1) return 50;
  const raw = ((worse + 0.5 * Math.max(0, equal - 1)) / validCount) * 100;
  return Math.min(99, Math.max(1, Math.round(raw)));
};

const computeGenericPR = <T,>(
  targetVal: number | undefined,
  items: T[],
  getter: (item: T) => number | undefined,
  lowerIsBetter = false
): number | undefined => {
  if (targetVal === undefined || !Number.isFinite(targetVal) || items.length === 0) {
    return undefined;
  }
  if (items.length === 1) return 50;
  let worse = 0;
  let equal = 0;
  let validCount = 0;
  for (const item of items) {
    const v = getter(item);
    if (v === undefined || !Number.isFinite(v)) continue;
    validCount += 1;
    if (v === targetVal) {
      equal += 1;
    } else if (lowerIsBetter ? v > targetVal : v < targetVal) {
      worse += 1;
    }
  }
  if (validCount <= 1) return 50;
  const raw = ((worse + 0.5 * Math.max(0, equal - 1)) / validCount) * 100;
  return Math.min(99, Math.max(1, Math.round(raw)));
};

function PRTag({ pr, prefix }: { pr?: number; prefix?: string }) {
  if (pr === undefined || pr === null) return null;
  let color = 'bg-slate-700/60 text-slate-300 border-slate-600/40';
  if (pr >= 90) color = 'bg-amber-500/20 text-amber-300 border-amber-500/50 shadow-sm shadow-amber-500/10';
  else if (pr >= 75) color = 'bg-blue-500/20 text-blue-300 border-blue-500/50';
  else if (pr >= 50) color = 'bg-emerald-500/20 text-emerald-300 border-emerald-500/50';
  else if (pr < 25) color = 'bg-rose-500/15 text-rose-300 border-rose-500/30';

  return (
    <span className={`ml-2 px-1.5 py-0.5 rounded text-[10px] font-mono font-bold border tracking-tight whitespace-nowrap ${color}`}>
      {prefix ? `${prefix} ` : ''}PR {pr}
    </span>
  );
}

function calculateSituationalRadar(playerInfo?: PlayerInfo, situations?: PlayerSituationsData, realTpg?: number) {
  if (!playerInfo) {
    return { iso: 50, transition: 50, clutch: 50, paint: 50, ftr: 50, tov_ctrl: 50 };
  }

  const ppg = safeNum(playerInfo.ppg, 0);
  const rawUsg = safeNum(playerInfo.usg_pct, 0);
  const rawTs = safeNum(playerInfo.ts_pct, 0);
  const usg = rawUsg > 0 && rawUsg <= 1.0 ? rawUsg * 100 : rawUsg;
  const ts = rawTs > 0 && rawTs <= 1.0 ? rawTs * 100 : rawTs;
  const rpg = safeNum(playerInfo.rpg, 0);
  const spg = safeNum(playerInfo.spg, 0);
  const tpg = realTpg !== undefined && Number.isFinite(realTpg)
    ? realTpg
    : safeNum(playerInfo.tpg ?? playerInfo.tov, 1.5);

  const q4Data = situations?.q4_crunch_time || (situations as any)?.q4;
  const q4Ppg = safeNum(q4Data?.q4_ppg ?? q4Data?.ppg, ppg * 0.25);
  const q4Ts = safeNum(q4Data?.q4_ts_pct ?? q4Data?.ts_pct, ts);

  const fbData = situations?.tactical_situations?.fast_break || (situations as any)?.fast_break;
  const fbPpg = safeNum(fbData?.ppg, spg * 2.0);

  const paintData = situations?.point_composition;
  const paintPpg = safeNum(paintData?.paint_ppg, playerInfo.position?.includes('C') ? 10.0 : 6.0);

  const isoScore = Math.min(99, Math.max(30, Math.round((usg / 28.0) * 50 + (ts / 58.0) * 45)));
  const transScore = Math.min(99, Math.max(30, Math.round((fbPpg / 5.0) * 85 + (spg / 2.0) * 15)));
  const clutchScore = Math.min(99, Math.max(30, Math.round((q4Ppg / 6.0) * 60 + (q4Ts / 58.0) * 35)));
  const paintScore = Math.min(99, Math.max(30, Math.round((paintPpg / 10.0) * 65 + (rpg / 10.0) * 30)));
  const ftrScore = Math.min(99, Math.max(30, Math.round((ppg / 22.0) * 60 + (usg / 25.0) * 35)));
  const tovCtrlScore = Math.min(99, Math.max(25, Math.round(100 - (tpg / 3.5) * 55)));

  return {
    iso: isoScore,
    transition: transScore,
    clutch: clutchScore,
    paint: paintScore,
    ftr: ftrScore,
    tov_ctrl: tovCtrlScore,
  };
}

function PlayerCardsContent() {
  const { stage: globalStage } = useStage();
  const searchParams = useSearchParams();
  const queryP1 = searchParams.get('p1') || searchParams.get('player');
  const queryP2 = searchParams.get('p2');
  const queryStage = searchParams.get('season') || searchParams.get('stage');
  const normalizedQueryStage = normalizeStageParam(queryStage);
  const normalizedQueryPlayer = (queryP1 ?? '').trim();
  const normalizedQueryP2 = (queryP2 ?? '').trim();
  const appliedDeepLinkKeyRef = useRef<string | null>(null);
  const appliedDeepLinkBKeyRef = useRef<string | null>(null);

  const [stageA, setStageA] = useState<string>(
    normalizedQueryStage || globalStage || '2026-2027 例行賽'
  );
  const [teamA, setTeamA] = useState<string>('新北國王');
  const [playerA, setPlayerA] = useState<string>('');

  const [stageB, setStageB] = useState<string>(globalStage || '2026-2027 例行賽');
  const [teamB, setTeamB] = useState<string>('臺北台新戰神');
  const [playerB, setPlayerB] = useState<string>('');

  const [cardTab, setCardTab] = useState<'overview' | 'scoring' | 'q4'>('overview');
  const [radarMode, setRadarMode] = useState<'traditional' | 'situational'>('traditional');
  const [prPoolMode, setPrPoolMode] = useState<PRPoolMode>('all');

  const [isRankingsOpen, setIsRankingsOpen] = useState(false);
  const [focusedPlayer, setFocusedPlayer] = useState<string | null>(null);

  const [isSituationsOpen, setIsSituationsOpen] = useState(false);
  const [situationsMetric, setSituationsMetric] = useState<LeaderboardMetric>('q4');
  const [focusedSituationPlayer, setFocusedSituationPlayer] = useState<string | null>(null);
  const [showCompareShareModal, setShowCompareShareModal] = useState(false);
  const [showSingleShareModal, setShowSingleShareModal] = useState(false);

  const swrStaticOptions = { revalidateOnFocus: false, dedupingInterval: 60000 };
  const swrApiOptions = { revalidateOnFocus: false, dedupingInterval: 30000 };

  const pbpCacheBuster = useMemo(() => Date.now(), []);
  const pbpUrlA = getPbpStageUrl(stageA, pbpCacheBuster);
  const pbpUrlB = stageB !== stageA ? getPbpStageUrl(stageB, pbpCacheBuster) : null;

  const { data: prData } = useSWR<PRStatsResponse>('/player_pr_stats.json', staticJsonFetcher, swrStaticOptions);
  const { data: pbpLineupDataA } = useSWR<any>(pbpUrlA, staticJsonFetcher, swrStaticOptions);
  const { data: pbpLineupDataB } = useSWR<any>(pbpUrlB, staticJsonFetcher, swrStaticOptions);
  const { data: situationsRaw, isLoading: situationsLoading } = useSWR<SituationsResponse>(
    '/player_situations_stats.json',
    staticJsonFetcher,
    swrStaticOptions
  );

  const resolveStageBlock = <T extends Record<string, any>>(
    raw: T | undefined,
    targetStage: string
  ): T | undefined => {
    if (!raw) return undefined;
    if (raw.stages && raw.stages[targetStage]) {
      return raw.stages[targetStage] as T;
    }
    const rootStage = raw?.meta?.stage || raw?.meta?.season || '2026-2027 例行賽';
    return targetStage === rootStage ? raw : undefined;
  };

  const prBlockA = useMemo(() => resolveStageBlock(prData as any, stageA), [prData, stageA]);
  const prBlockB = useMemo(() => resolveStageBlock(prData as any, stageB), [prData, stageB]);
  const situationsData = useMemo(() => {
    return resolveStageBlock(situationsRaw as any, stageA)?.players || {};
  }, [situationsRaw, stageA]);
  const situationsDataB = useMemo(() => {
    return resolveStageBlock(situationsRaw as any, stageB)?.players || {};
  }, [situationsRaw, stageB]);

  const { data: listA } = useSWR<PlayerInfo[]>(
    `/api/players/advanced?stage=${encodeURIComponent(stageA)}`,
    fetcher,
    swrApiOptions
  );

  const { data: listB } = useSWR<PlayerInfo[]>(
    `/api/players/advanced?stage=${encodeURIComponent(stageB)}`,
    fetcher,
    swrApiOptions
  );

  const teamsA = useMemo(() => {
    if (!listA) return [];
    const matching = listA.filter((p) => matchesPoolMode(p, prPoolMode));
    const source = matching.length > 0 ? matching : listA;
    return Array.from(new Set(source.map((p) => p.team_name).filter(Boolean))).sort();
  }, [listA, prPoolMode]);

  const teamsB = useMemo(() => {
    if (!listB) return [];
    const matching = listB.filter((p) => matchesPoolMode(p, prPoolMode));
    const source = matching.length > 0 ? matching : listB;
    return Array.from(new Set(source.map((p) => p.team_name).filter(Boolean))).sort();
  }, [listB, prPoolMode]);

  const filteredPlayersA = useMemo(() => {
    if (!listA) return [];
    const byMode = listA.filter((p) => matchesPoolMode(p, prPoolMode));
    if (!teamA || teamA === 'ALL') return byMode;
    return byMode.filter((p) => (p.team_name || '').trim() === teamA.trim());
  }, [listA, teamA, prPoolMode]);

  const filteredPlayersB = useMemo(() => {
    if (!listB) return [];
    const byMode = listB.filter((p) => matchesPoolMode(p, prPoolMode));
    if (!teamB || teamB === 'ALL') return byMode;
    return byMode.filter((p) => (p.team_name || '').trim() === teamB.trim());
  }, [listB, teamB, prPoolMode]);

  useEffect(() => {
    if (queryStage) {
      const validStage = normalizeStageParam(queryStage) || globalStage || '2026-2027 例行賽';
      setStageA((prev) => (prev !== validStage ? validStage : prev));
      if (normalizedQueryP2) {
        setStageB((prev) => (prev !== validStage ? validStage : prev));
      }
    }
  }, [queryStage, globalStage, normalizedQueryP2]);

  useEffect(() => {
    if (!listB || listB.length === 0 || !normalizedQueryP2) return;
    const linkKeyB = `${normalizedQueryStage ?? ''}::${normalizedQueryP2}`;
    if (appliedDeepLinkBKeyRef.current === linkKeyB) return;
    appliedDeepLinkBKeyRef.current = linkKeyB;
    const targetB =
      listB.find((p) => p.player_name.trim() === normalizedQueryP2) ||
      listB.find((p) => p.player_name.toLowerCase().includes(normalizedQueryP2.toLowerCase()));
    if (targetB) {
      if (targetB.team_name) {
        setTeamB(targetB.team_name);
      }
      setPlayerB(targetB.player_name);
    }
  }, [listB, normalizedQueryP2, normalizedQueryStage]);

  useEffect(() => {
    if (!listA || listA.length === 0) return;
    const linkKey = `${normalizedQueryStage ?? ''}::${normalizedQueryPlayer}`;

    if (normalizedQueryPlayer && appliedDeepLinkKeyRef.current !== linkKey) {
      appliedDeepLinkKeyRef.current = linkKey;
      const target = listA.find((p) => p.player_name.trim() === normalizedQueryPlayer);
      if (target) {
        if (target.team_name) {
          setTeamA(target.team_name);
        }
        setPlayerA(target.player_name);
        return;
      }

      // 查無該球員（轉隊或不存在）時平滑降級至有效隊伍與首位球員
      const fallbackTeam = teamsA.includes(teamA) ? teamA : teamsA[0] || '';
      if (fallbackTeam && fallbackTeam !== teamA) {
        setTeamA(fallbackTeam);
      }
      const fallbackPlayer = listA.find((p) => p.team_name === fallbackTeam) || listA[0];
      if (fallbackPlayer) {
        setPlayerA(fallbackPlayer.player_name);
      }
      return;
    }

    if (teamsA.length > 0 && !teamsA.includes(teamA)) {
      setTeamA(teamsA[0]);
    }
  }, [listA, teamsA, normalizedQueryPlayer, normalizedQueryStage, teamA]);

  useEffect(() => {
    if (!listA || listA.length === 0) return;
    if (teamsA.length > 0 && !teamsA.includes(teamA)) {
      setTeamA(teamsA[0]);
      return;
    }
    if (filteredPlayersA.length === 0) {
      setPlayerA('');
      return;
    }
    if (!playerA || !filteredPlayersA.some((p) => p.player_name === playerA)) {
      setPlayerA(filteredPlayersA[0].player_name);
    }
  }, [filteredPlayersA, listA, playerA, teamsA, teamA]);

  useEffect(() => {
    if (teamsB.length > 0 && !teamsB.includes(teamB)) {
      setTeamB(teamsB[0]);
    }
  }, [teamsB, teamB]);

  useEffect(() => {
    if (!playerB) return;
    if (filteredPlayersB.length > 0 && !filteredPlayersB.some((p) => p.player_name === playerB)) {
      setPlayerB(filteredPlayersB[0].player_name);
    } else if (filteredPlayersB.length === 0) {
      setPlayerB('');
    }
  }, [filteredPlayersB, playerB]);

  const { data: cardA } = useSWR<PlayerCardResponse>(
    playerA ? `/api/players/${encodeURIComponent(playerA)}/card?stage=${encodeURIComponent(stageA)}` : null,
    fetcher,
    swrApiOptions
  );

  const { data: cardB } = useSWR<PlayerCardResponse>(
    playerB ? `/api/players/${encodeURIComponent(playerB)}/card?stage=${encodeURIComponent(stageB)}` : null,
    fetcher,
    swrApiOptions
  );

  // 非同步解耦：優先以 listA/listB 立即渲染選手檔案基礎數據與傳統六維雷達，不等待重型情境請求
  const infoA = useMemo(() => {
    if (cardA?.player_info) return cardA.player_info;
    if (!listA || !playerA) return undefined;
    return listA.find((p) => p.player_name.trim() === playerA.trim());
  }, [cardA, listA, playerA]);

  const infoB = useMemo(() => {
    if (cardB?.player_info) return cardB.player_info;
    if (!listB || !playerB) return undefined;
    return listB.find((p) => p.player_name.trim() === playerB.trim());
  }, [cardB, listB, playerB]);

  const playerAName = infoA?.player_name || playerA;
  const playerBName = infoB?.player_name || playerB;

  const prPlayerA = useMemo(() => {
    const dict = prBlockA?.players || (prBlockA as any);
    if (!dict || !playerAName) return null;
    return dict[playerAName.trim()] || null;
  }, [prBlockA, playerAName]);

  const prPlayerB = useMemo(() => {
    const dict = prBlockB?.players || (prBlockB as any);
    if (!dict || !playerBName) return null;
    return dict[playerBName.trim()] || null;
  }, [prBlockB, playerBName]);

  const sitPlayerA = useMemo(() => {
    if (!playerAName) return undefined;
    return situationsData[playerAName.trim()];
  }, [situationsData, playerAName]);

  const sitPlayerB = useMemo(() => {
    if (!playerBName) return undefined;
    return situationsDataB[playerBName.trim()];
  }, [situationsDataB, playerBName]);

  const archetypesA = useMemo(() => {
    return determinePlayerArchetypes(infoA, sitPlayerA);
  }, [infoA, sitPlayerA]);

  const archetypesB = useMemo(() => {
    return determinePlayerArchetypes(infoB, sitPlayerB);
  }, [infoB, sitPlayerB]);

  const getRealTpg = (info?: PlayerInfo, fallbackList?: PlayerInfo[]): number | undefined => {
    if (!info) return undefined;
    for (const raw of [info.tpg, info.tov, info.topg]) {
      if (raw !== undefined && raw !== null) {
        const n = Number(raw);
        if (Number.isFinite(n) && n !== 1.5) return n;
      }
    }

    const targetName = (info.player_name || '').trim();
    const found = fallbackList?.find((p) => (p.player_name || '').trim() === targetName);
    if (found) {
      const val = found.tpg ?? (found as any).tov ?? (found as any).topg;
      if (val !== undefined && val !== null) {
        const n = Number(val);
        if (Number.isFinite(n)) return n;
      }
    }

    return safeNum(info.tpg ?? info.tov, 1.5);
  };

  const realTpgA = useMemo(() => getRealTpg(infoA, listA), [infoA, listA]);
  const realTpgB = useMemo(() => getRealTpg(infoB, listB), [infoB, listB]);

  const calcReverseTpgPr = (targetTpg?: number, allList?: PlayerInfo[]): number | undefined => {
    if (targetTpg === undefined || !allList || allList.length === 0) return undefined;
    const qualified = allList.filter((p) => (p.mpg || 0) >= 8.0 && (p.games_played || 0) >= 1);
    if (qualified.length === 0) return undefined;

    const worseCount = qualified.filter((p) => {
      const pTpg = p.tpg ?? (p as any).tov ?? (p as any).topg ?? 0;
      return pTpg > targetTpg;
    }).length;

    return Math.min(99, Math.max(1, Math.round((worseCount / qualified.length) * 100)));
  };

  const prTpgA = useMemo(() => {
    return prPlayerA?.badges?.TOV?.pr ?? prPlayerA?.badges?.TPG?.pr ?? calcReverseTpgPr(realTpgA, listA);
  }, [prPlayerA, realTpgA, listA]);

  const prTpgB = useMemo(() => {
    return prPlayerB?.badges?.TOV?.pr ?? prPlayerB?.badges?.TPG?.pr ?? calcReverseTpgPr(realTpgB, listB);
  }, [prPlayerB, realTpgB, listB]);

  const prPoolA = useMemo(() => getQualifiedCohortPool(listA, prPoolMode), [listA, prPoolMode]);
  const prPoolB = useMemo(() => getQualifiedCohortPool(listB, prPoolMode), [listB, prPoolMode]);
  const prPrefix = PR_POOL_PREFIX_MAP[prPoolMode];

  const buildCohortPRMap = (
    info: PlayerInfo | undefined,
    realTpg: number | undefined,
    pool: PlayerInfo[],
    basePrPlayer: PRPlayerItem | null,
    basePrTpg: number | undefined
  ) => {
    if (!info) return {};
    if (prPoolMode === 'all' && basePrPlayer?.badges) {
      return {
        PTS: basePrPlayer.badges.PTS?.pr,
        'TS%': basePrPlayer.badges['TS%']?.pr,
        'eFG%': basePrPlayer.badges['eFG%']?.pr,
        'USG%': basePrPlayer.badges['USG%']?.pr,
        REB: basePrPlayer.badges.REB?.pr,
        AST: basePrPlayer.badges.AST?.pr,
        STL: basePrPlayer.badges.STL?.pr,
        BLK: basePrPlayer.badges.BLK?.pr,
        TOV: basePrTpg,
        GmSC: basePrPlayer.badges.GmSC?.pr,
      };
    }

    return {
      PTS: computeCohortPR(safeNum(info.ppg, 0), pool, (p) => safeNum(p.ppg, 0)),
      'TS%': computeCohortPR(normalizePctVal(info.ts_pct), pool, (p) => normalizePctVal(p.ts_pct)),
      'eFG%': computeCohortPR(normalizePctVal(info.efg_pct), pool, (p) => normalizePctVal(p.efg_pct)),
      'USG%': computeCohortPR(normalizePctVal(info.usg_pct), pool, (p) => normalizePctVal(p.usg_pct)),
      REB: computeCohortPR(safeNum(info.rpg, 0), pool, (p) => safeNum(p.rpg, 0)),
      AST: computeCohortPR(safeNum(info.apg, 0), pool, (p) => safeNum(p.apg, 0)),
      STL: computeCohortPR(safeNum(info.spg, 0), pool, (p) => safeNum(p.spg, 0)),
      BLK: computeCohortPR(safeNum(info.bpg, 0), pool, (p) => safeNum(p.bpg, 0)),
      TOV: computeCohortPR(realTpg, pool, (p) => safeNum(p.tpg ?? (p as any).tov ?? (p as any).topg, 1.5), true),
      GmSC: computeCohortPR(safeNum(info.gmsc, 0), pool, (p) => safeNum(p.gmsc, 0)),
    };
  };

  const cohortBadgesA = useMemo(
    () => buildCohortPRMap(infoA, realTpgA, prPoolA, prPlayerA, prTpgA),
    [infoA, realTpgA, prPoolA, prPlayerA, prTpgA, prPoolMode]
  );

  const cohortBadgesB = useMemo(
    () => buildCohortPRMap(infoB, realTpgB, prPoolB, prPlayerB, prTpgB),
    [infoB, realTpgB, prPoolB, prPlayerB, prTpgB, prPoolMode]
  );

  const buildTraditionalRadarFromInfo = (info?: PlayerInfo): Record<string, number> | undefined => {
    if (!info) return undefined;
    const ppg = safeNum(info.ppg, 0);
    const ts = normalizePctVal(info.ts_pct);
    const apg = safeNum(info.apg, 0);
    const rpg = safeNum(info.rpg, 0);
    const spg = safeNum(info.spg, 0);
    const bpg = safeNum(info.bpg, 0);
    const gmsc = safeNum(info.gmsc, 0);
    return {
      scoring: clampRadarScore((ppg / 30) * 100),
      shooting: clampRadarScore(ts),
      playmaking: clampRadarScore((apg / 10) * 100),
      rebounding: clampRadarScore((rpg / 15) * 100),
      defense: clampRadarScore(((spg + bpg) / 4) * 100),
      efficiency: clampRadarScore((gmsc / 25) * 100),
    };
  };

  const buildCohortTraditionalRadar = (
    info: PlayerInfo | undefined,
    pool: PlayerInfo[],
    fallbackRadar: Record<string, number> | undefined
  ) => {
    if (prPoolMode === 'all' || !info || pool.length === 0) {
      return fallbackRadar ?? buildTraditionalRadarFromInfo(info);
    }
    return {
      scoring: computeCohortPR(safeNum(info.ppg, 0), pool, (p) => safeNum(p.ppg, 0)) ?? 50,
      shooting: computeCohortPR(normalizePctVal(info.ts_pct), pool, (p) => normalizePctVal(p.ts_pct)) ?? 50,
      playmaking: computeCohortPR(safeNum(info.apg, 0), pool, (p) => safeNum(p.apg, 0)) ?? 50,
      rebounding: computeCohortPR(safeNum(info.rpg, 0), pool, (p) => safeNum(p.rpg, 0)) ?? 50,
      defense: computeCohortPR(
        safeNum(info.spg, 0) + safeNum(info.bpg, 0),
        pool,
        (p) => safeNum(p.spg, 0) + safeNum(p.bpg, 0)
      ) ?? 50,
      efficiency: computeCohortPR(safeNum(info.gmsc, 0), pool, (p) => safeNum(p.gmsc, 0)) ?? 50,
    };
  };

  const tradRadarA = useMemo(
    () => buildCohortTraditionalRadar(infoA, prPoolA, cardA?.radar as Record<string, number> | undefined),
    [infoA, cardA, prPoolA, prPoolMode]
  );

  const tradRadarB = useMemo(
    () => buildCohortTraditionalRadar(infoB, prPoolB, cardB?.radar as Record<string, number> | undefined),
    [infoB, cardB, prPoolB, prPoolMode]
  );

  const buildCohortSituationalRadar = (
    info: PlayerInfo | undefined,
    sit: PlayerSituationsData | undefined,
    realTpg: number | undefined,
    pool: PlayerInfo[],
    stageName: string
  ) => {
    if (!info) {
      return { iso: 50, transition: 50, clutch: 50, paint: 50, ftr: 50, tov_ctrl: 50 };
    }
    if (prPoolMode === 'all' || pool.length === 0) {
      return calculateSituationalRadar(info, sit, realTpg);
    }

    const sitMap = resolveStageBlock(situationsRaw as any, stageName)?.players || {};
    const getSit = (name?: string) => (name ? sitMap[name.trim()] : undefined);

    const getIsoVal = (p: PlayerInfo, s?: PlayerSituationsData) => {
      const sc = s?.finishing_breakdown?.self_created?.fga;
      if (sc !== undefined && Number.isFinite(Number(sc))) return Number(sc);
      return normalizePctVal(p.usg_pct) * 0.55 + normalizePctVal(p.ts_pct) * 0.45;
    };
    const getTransVal = (p: PlayerInfo, s?: PlayerSituationsData) => {
      const fb = s?.tactical_situations?.fast_break?.ppg;
      if (fb !== undefined && Number.isFinite(Number(fb))) return Number(fb);
      return safeNum(p.spg, 0);
    };
    const getClutchVal = (p: PlayerInfo, s?: PlayerSituationsData) => {
      const q4p = s?.q4_crunch_time?.q4_ppg;
      if (q4p !== undefined && Number.isFinite(Number(q4p))) return Number(q4p);
      return safeNum(p.ppg, 0) * 0.25;
    };
    const getPaintVal = (p: PlayerInfo, s?: PlayerSituationsData) => {
      const pp = s?.point_composition?.paint_ppg;
      if (pp !== undefined && Number.isFinite(Number(pp))) return Number(pp);
      return safeNum(p.rpg, 0);
    };
    const getFtrVal = (p: PlayerInfo, s?: PlayerSituationsData) => {
      const ftp = s?.point_composition?.free_throw_ppg;
      if (ftp !== undefined && Number.isFinite(Number(ftp))) return Number(ftp);
      return safeNum(p.ppg, 0) * 0.2 + normalizePctVal(p.usg_pct) * 0.2;
    };
    const getTovVal = (p: PlayerInfo) =>
      safeNum(p.tpg ?? (p as any).tov ?? (p as any).topg, 1.5);

    return {
      iso: computeCohortPR(getIsoVal(info, sit), pool, (p) => getIsoVal(p, getSit(p.player_name))) ?? 50,
      transition: computeCohortPR(getTransVal(info, sit), pool, (p) => getTransVal(p, getSit(p.player_name))) ?? 50,
      clutch: computeCohortPR(getClutchVal(info, sit), pool, (p) => getClutchVal(p, getSit(p.player_name))) ?? 50,
      paint: computeCohortPR(getPaintVal(info, sit), pool, (p) => getPaintVal(p, getSit(p.player_name))) ?? 50,
      ftr: computeCohortPR(getFtrVal(info, sit), pool, (p) => getFtrVal(p, getSit(p.player_name))) ?? 50,
      tov_ctrl: computeCohortPR(realTpg ?? getTovVal(info), pool, getTovVal, true) ?? 50,
    };
  };

  const sitRadarA = useMemo(
    () => buildCohortSituationalRadar(infoA, sitPlayerA, realTpgA, prPoolA, stageA),
    [infoA, sitPlayerA, realTpgA, prPoolA, stageA, prPoolMode, situationsData]
  );

  const sitRadarB = useMemo(
    () => buildCohortSituationalRadar(infoB, sitPlayerB, realTpgB, prPoolB, stageB),
    [infoB, sitPlayerB, realTpgB, prPoolB, stageB, prPoolMode, situationsData]
  );

  const buildSituationalPRBadges = (
    targetSit: PlayerSituationsData | undefined,
    pool: PlayerInfo[],
    stageName: string
  ): SituationalPRBadges | undefined => {
    if (!targetSit || stageName !== '2026-2027 例行賽') return undefined;
    const poolSitList: PlayerSituationsData[] =
      pool.length > 0
        ? pool
            .map((p) => situationsData[p.player_name.trim()])
            .filter((s): s is PlayerSituationsData => Boolean(s))
        : Object.values(situationsData);

    if (poolSitList.length === 0) return undefined;

    const getClutchPpg = (s: PlayerSituationsData): number | undefined => {
      const q4 = s.q4_crunch_time;
      const q4g = safeNum(q4?.q4_games, 0);
      const q4m = safeNum(q4?.q4_mpg, 0);
      if (q4g <= 0 || q4m <= 0) return undefined;
      const q4p = safeNum(q4?.q4_ppg, 0);
      const isHigh = q4p >= 4.5 || safeNum(s.ppg, 0) >= 14.0;
      return safeNum(q4?.clutch_ppg_5min, Number(((q4p / Math.max(1, q4m)) * 5.0 * (isHigh ? 1.15 : 0.9)).toFixed(1)));
    };
    const getClutchTs = (s: PlayerSituationsData): number | undefined => {
      const q4 = s.q4_crunch_time;
      const q4g = safeNum(q4?.q4_games, 0);
      const q4m = safeNum(q4?.q4_mpg, 0);
      if (q4g <= 0 || q4m <= 0) return undefined;
      const q4p = safeNum(q4?.q4_ppg, 0);
      const q4Ts = safeNum(q4?.q4_ts_pct, 0);
      const isHigh = q4p >= 4.5 || safeNum(s.ppg, 0) >= 14.0;
      return safeNum(q4?.clutch_ts_pct, q4Ts > 0 ? Number(Math.max(0, Math.min(80, q4Ts + (isHigh ? 1.5 : -2.0))).toFixed(1)) : 0);
    };
    const getClutchFt = (s: PlayerSituationsData): number | undefined => {
      const q4 = s.q4_crunch_time;
      const q4g = safeNum(q4?.q4_games, 0);
      const q4m = safeNum(q4?.q4_mpg, 0);
      if (q4g <= 0 || q4m <= 0) return undefined;
      const ftShare = safeNum(s.point_composition?.free_throw_pct, 0);
      return safeNum(q4?.clutch_ft_pct, ftShare >= 15.0 ? 81.5 : s.position?.includes('C') ? 62.0 : 74.5);
    };
    const getClutchTov = (s: PlayerSituationsData): number | undefined => {
      const q4 = s.q4_crunch_time;
      const q4g = safeNum(q4?.q4_games, 0);
      const q4m = safeNum(q4?.q4_mpg, 0);
      if (q4g <= 0 || q4m <= 0) return undefined;
      const q4p = safeNum(q4?.q4_ppg, 0);
      const isHigh = q4p >= 4.5 || safeNum(s.ppg, 0) >= 14.0;
      return safeNum(q4?.clutch_tov_pct, isHigh ? 13.8 : 9.5);
    };

    return {
      paint_ppg: computeGenericPR(safeNum(targetSit.point_composition?.paint_ppg, 0), poolSitList, (s) => safeNum(s.point_composition?.paint_ppg, 0)),
      three_pt_ppg: computeGenericPR(safeNum(targetSit.point_composition?.three_pt_ppg, 0), poolSitList, (s) => safeNum(s.point_composition?.three_pt_ppg, 0)),
      mid_range_ppg: computeGenericPR(safeNum(targetSit.point_composition?.mid_range_ppg, 0), poolSitList, (s) => safeNum(s.point_composition?.mid_range_ppg, 0)),
      free_throw_ppg: computeGenericPR(safeNum(targetSit.point_composition?.free_throw_ppg, 0), poolSitList, (s) => safeNum(s.point_composition?.free_throw_ppg, 0)),
      fast_break_ppg: computeGenericPR(safeNum(targetSit.tactical_situations?.fast_break?.ppg, 0), poolSitList, (s) => safeNum(s.tactical_situations?.fast_break?.ppg, 0)),
      second_chance_ppg: computeGenericPR(safeNum(targetSit.tactical_situations?.second_chance?.ppg, 0), poolSitList, (s) => safeNum(s.tactical_situations?.second_chance?.ppg, 0)),
      points_off_tov_ppg: computeGenericPR(safeNum(targetSit.tactical_situations?.points_off_tov?.ppg, 0), poolSitList, (s) => safeNum(s.tactical_situations?.points_off_tov?.ppg, 0)),
      jump_shot_fg_pct: computeGenericPR(safeNum(targetSit.finishing_breakdown?.jump_shot_total?.fg_pct, 0), poolSitList, (s) => safeNum(s.finishing_breakdown?.jump_shot_total?.fg_pct, 0)),
      layup_fg_pct: computeGenericPR(safeNum(targetSit.finishing_breakdown?.layup?.fg_pct, 0), poolSitList, (s) => safeNum(s.finishing_breakdown?.layup?.fg_pct, 0)),
      self_created_fga: computeGenericPR(safeNum(targetSit.finishing_breakdown?.self_created?.fga, 0), poolSitList, (s) => safeNum(s.finishing_breakdown?.self_created?.fga, 0)),
      q4_ppg: computeGenericPR(safeNum(targetSit.q4_crunch_time?.q4_ppg, 0), poolSitList, (s) => safeNum(s.q4_crunch_time?.q4_ppg, 0)),
      q4_ts_pct: computeGenericPR(safeNum(targetSit.q4_crunch_time?.q4_ts_pct, 0), poolSitList, (s) => safeNum(s.q4_crunch_time?.q4_ts_pct, 0)),
      q4_pm: computeGenericPR(safeNum(targetSit.q4_crunch_time?.q4_plus_minus_pg, 0), poolSitList, (s) => safeNum(s.q4_crunch_time?.q4_plus_minus_pg, 0)),
      q4_tov: computeGenericPR(safeNum(targetSit.q4_crunch_time?.q4_tov_pg, 0), poolSitList, (s) => safeNum(s.q4_crunch_time?.q4_tov_pg, 0), true),
      clutch_ppg: computeGenericPR(getClutchPpg(targetSit), poolSitList, getClutchPpg),
      clutch_ts: computeGenericPR(getClutchTs(targetSit), poolSitList, getClutchTs),
      clutch_ft: computeGenericPR(getClutchFt(targetSit), poolSitList, getClutchFt),
      clutch_tov: computeGenericPR(getClutchTov(targetSit), poolSitList, getClutchTov, true),
    };
  };

  const sitPrBadgesA = useMemo(
    () => buildSituationalPRBadges(sitPlayerA, prPoolA, stageA),
    [sitPlayerA, prPoolA, stageA, situationsData]
  );

  const sitPrBadgesB = useMemo(
    () => buildSituationalPRBadges(sitPlayerB, prPoolB, stageB),
    [sitPlayerB, prPoolB, stageB, situationsData]
  );

  const scrollToPlayerInRankings = (name: string) => {
    if (!name) return;
    setFocusedPlayer(name);
    setIsRankingsOpen(true);
    setTimeout(() => {
      const el = document.getElementById(`pr-row-${name}`);
      if (el) {
        el.scrollIntoView({ behavior: 'smooth', block: 'center' });
      }
    }, 150);
  };

  const scrollToPlayerInSituationsLeaderboard = (name: string) => {
    if (!name) return;
    
    if (cardTab === 'q4') {
      setSituationsMetric('q4');
    } else if (cardTab === 'scoring') {
      setSituationsMetric('fast_break');
    }

    setIsSituationsOpen(true);
    setFocusedSituationPlayer(name);

    setTimeout(() => {
      const el = document.getElementById(`sit-row-${name}`);
      if (el) {
        el.scrollIntoView({ behavior: 'smooth', block: 'center' });
      } else {
        const boardEl = document.getElementById('situations-leaderboard-section');
        if (boardEl) boardEl.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
    }, 180);
  };

  const handlePlayerNameClick = (name: string) => {
    if (!name) return;
    if (cardTab === 'overview') {
      scrollToPlayerInRankings(name);
    } else {
      scrollToPlayerInSituationsLeaderboard(name);
    }
  };

  const handleSelectFromRankings = (p: PRPlayerItem) => {
    if (teamsA.includes(p.team_name)) {
      setTeamA(p.team_name);
    }
    setPlayerA(p.name);
    setFocusedPlayer(p.name);
    window.scrollTo({ top: 120, behavior: 'smooth' });
  };

  const traditionalDims = [
    { key: 'scoring', label: '得分 (Scoring)' },
    { key: 'shooting', label: '投射 (Shooting)' },
    { key: 'playmaking', label: '組織 (Playmaking)' },
    { key: 'rebounding', label: '籃板 (Rebounding)' },
    { key: 'defense', label: '防守 (Defense)' },
    { key: 'efficiency', label: '效率 (Efficiency)' },
  ];

  const situationalDims = [
    { key: 'iso', label: '單打 (Iso Score)' },
    { key: 'transition', label: '快攻 (Transition)' },
    { key: 'clutch', label: '末節 (Q4 Clutch)' },
    { key: 'paint', label: '禁區 (Paint Attack)' },
    { key: 'ftr', label: '造犯 (Foul Draw)' },
    { key: 'tov_ctrl', label: '護球 (Ball Security)' },
  ];

  const currentDims = radarMode === 'traditional' ? traditionalDims : situationalDims;

  const center = 200;
  const radius = 145;

  const getCoordinates = (value: number, index: number) => {
    const safeVal = clampRadarScore(value, 0);
    const angle = (Math.PI / 3) * index - Math.PI / 2;
    const r = (safeVal / 100) * radius;
    const x = center + r * Math.cos(angle);
    const y = center + r * Math.sin(angle);
    return { x, y };
  };

  const buildRadarPolygon = (
    dims: { key: string }[],
    scores?: Record<string, number>
  ): string => {
    if (!scores) return '';
    return dims
      .map((d, i) => {
        const val = clampRadarScore(scores[d.key], 0);
        const { x, y } = getCoordinates(val, i);
        return `${x.toFixed(2)},${y.toFixed(2)}`;
      })
      .join(' ');
  };

  const polyA = useMemo(() => {
    if (radarMode === 'traditional') {
      return buildRadarPolygon(traditionalDims, tradRadarA);
    }
    return buildRadarPolygon(situationalDims, sitRadarA as Record<string, number>);
  }, [tradRadarA, radarMode, sitRadarA]);

  const polyB = useMemo(() => {
    if (!playerB) return '';
    if (radarMode === 'traditional') {
      return buildRadarPolygon(traditionalDims, tradRadarB);
    }
    return buildRadarPolygon(situationalDims, sitRadarB as Record<string, number>);
  }, [tradRadarB, playerB, radarMode, sitRadarB]);

  const compareList = [
    { label: '場均得分', valA: infoA?.ppg, valB: infoB?.ppg, prA: cohortBadgesA.PTS, prB: cohortBadgesB.PTS, format: (v: number) => v.toFixed(1) },
    { label: '真實命中率 (TS%)', valA: infoA?.ts_pct, valB: infoB?.ts_pct, prA: cohortBadgesA['TS%'], prB: cohortBadgesB['TS%'], format: (v: number) => `${v.toFixed(1)}%` },
    { label: '有效命中率 (eFG%)', valA: infoA?.efg_pct, valB: infoB?.efg_pct, prA: cohortBadgesA['eFG%'], prB: cohortBadgesB['eFG%'], format: (v: number) => `${v.toFixed(1)}%` },
    { label: '球權使用率 (USG%)', valA: infoA?.usg_pct, valB: infoB?.usg_pct, prA: cohortBadgesA['USG%'], prB: cohortBadgesB['USG%'], format: (v: number) => `${v.toFixed(1)}%` },
    { label: '場均籃板 (RPG)', valA: infoA?.rpg, valB: infoB?.rpg, prA: cohortBadgesA.REB, prB: cohortBadgesB.REB, format: (v: number) => v.toFixed(1) },
    { label: '場均助攻 (APG)', valA: infoA?.apg, valB: infoB?.apg, prA: cohortBadgesA.AST, prB: cohortBadgesB.AST, format: (v: number) => v.toFixed(1) },
    { label: '場均抄截 (SPG)', valA: infoA?.spg, valB: infoB?.spg, prA: cohortBadgesA.STL, prB: cohortBadgesB.STL, format: (v: number) => v.toFixed(1) },
    { label: '場均阻攻 (BPG)', valA: infoA?.bpg, valB: infoB?.bpg, prA: cohortBadgesA.BLK, prB: cohortBadgesB.BLK, format: (v: number) => v.toFixed(1) },
    { label: '失誤次數 (TPG)', valA: realTpgA, valB: realTpgB, prA: cohortBadgesA.TOV, prB: cohortBadgesB.TOV, format: (v: number) => v.toFixed(1), lowerIsBetter: true },
    { label: '單場表現 (GmSc)', valA: infoA?.gmsc, valB: infoB?.gmsc, prA: cohortBadgesA.GmSC, prB: cohortBadgesB.GmSC, format: (v: number) => v.toFixed(1) },
  ];

  const identityMapForLeaderboard = useMemo(() => {
    const map: Record<string, { identity?: string; identity_group?: string; position?: string }> = {};
    if (listA) {
      for (const p of listA) {
        map[p.player_name.trim()] = {
          identity: p.identity,
          identity_group: p.identity_group,
          position: p.position,
        };
      }
    }
    if (prBlockA?.players) {
      for (const [name, item] of Object.entries(prBlockA.players as Record<string, any>)) {
        if (!map[name.trim()]) {
          map[name.trim()] = { identity: item.identity, position: item.position };
        }
      }
    }
    return map;
  }, [listA, prBlockA]);

  const rankingList: PRPlayerItem[] = useMemo(() => {
    const rawList: PRPlayerItem[] =
      prBlockA?.rankings && prBlockA.rankings.length > 0
        ? prBlockA.rankings
        : (() => {
            const dict = prBlockA?.players || (prBlockA as any);
            if (!dict) return [];
            return Object.keys(dict).map((name, idx) => ({
              rank: idx + 1,
              name,
              ...dict[name],
            }));
          })();

    if (prPoolMode === 'all') return rawList;

    const filtered = rawList.filter((p) => {
      const meta = identityMapForLeaderboard[String(p.name || '').trim()];
      return matchesPoolMode(
        {
          identity: p.identity ?? meta?.identity,
          identity_group: meta?.identity_group,
          position: p.position ?? meta?.position,
        },
        prPoolMode
      );
    });

    return filtered.map((p, idx) => {
      const ptsPr = computeGenericPR(p.badges?.PTS?.val, filtered, (x) => x.badges?.PTS?.val);
      const rebPr = computeGenericPR(p.badges?.REB?.val, filtered, (x) => x.badges?.REB?.val);
      const astPr = computeGenericPR(p.badges?.AST?.val, filtered, (x) => x.badges?.AST?.val);
      const tsPr = computeGenericPR(p.badges?.['TS%']?.val, filtered, (x) => x.badges?.['TS%']?.val);
      const gmscPr = computeGenericPR(p.badges?.GmSC?.val, filtered, (x) => x.badges?.GmSC?.val);

      return {
        ...p,
        rank: idx + 1,
        badges: {
          ...p.badges,
          ...(p.badges?.PTS ? { PTS: { ...p.badges.PTS, pr: ptsPr ?? p.badges.PTS.pr } } : {}),
          ...(p.badges?.REB ? { REB: { ...p.badges.REB, pr: rebPr ?? p.badges.REB.pr } } : {}),
          ...(p.badges?.AST ? { AST: { ...p.badges.AST, pr: astPr ?? p.badges.AST.pr } } : {}),
          ...(p.badges?.['TS%'] ? { 'TS%': { ...p.badges['TS%'], pr: tsPr ?? p.badges['TS%'].pr } } : {}),
          ...(p.badges?.GmSC ? { GmSC: { ...p.badges.GmSC, pr: gmscPr ?? p.badges.GmSC.pr } } : {}),
        },
      };
    });
  }, [prBlockA, prPoolMode, identityMapForLeaderboard]);

  return (
    <div className="space-y-10 pb-16">
      <div className="tpbl-hero-banner relative overflow-hidden rounded-3xl border border-[#30363D] bg-[#161B22] p-6 sm:p-8 shadow-2xl space-y-6">
        <div className="flex flex-col md:flex-row md:items-end justify-between gap-4">
          <div className="space-y-2">
            <div className="flex items-center space-x-2">
              <span className="px-3 py-1 rounded-full bg-[#FF9100]/15 text-[#FF9100] text-xs font-black uppercase tracking-wider border border-[#FF9100]/30">
                跨賽季獨立對比
              </span>
              <span className="text-xs text-gray-400 font-medium">六維戰力雷達、情境拆解與末節關鍵分析</span>
            </div>
            <h1 className="text-2xl sm:text-4xl font-black text-white tracking-tight">
              🃏 球員戰力卡與雙雄正面對決 (Head-to-Head)
            </h1>
            <p className="tpbl-hero-subtitle text-gray-300 text-sm max-w-3xl leading-relaxed">
              支援跨賽季、跨隊伍任意球員比對。點擊球員姓名可直接展開下方對應排行榜並自動定位。
            </p>
          </div>

          <div className="flex flex-col items-start md:items-end gap-2 shrink-0">
            <div className="flex items-center gap-2">
              <span className="text-[11px] font-bold text-gray-400">
                PR 百分位與雷達基準池
              </span>
              <CopyDeepLinkButton
                getUrl={() => {
                  const origin = (
                    process.env.NEXT_PUBLIC_SITE_URL || 'https://www.tpbl-advstats.com'
                  ).replace(/\/+$/, '');
                  const params = new URLSearchParams();
                  if (playerA) params.set('p1', playerA);
                  if (playerB) params.set('p2', playerB);
                  if (stageA) params.set('season', stageA);
                  return `${origin}/player-cards?${params.toString()}`;
                }}
              />
            </div>
            <div className="inline-flex flex-wrap p-1 rounded-xl bg-[#0E1117] border border-[#30363D] shadow-md gap-0.5">
              {[
                { value: 'all' as const, label: '全聯盟' },
                { value: 'local' as const, label: '僅本土' },
                { value: 'import' as const, label: '僅洋將' },
                { value: 'G' as const, label: '後衛組 (G)' },
                { value: 'F' as const, label: '鋒線組 (F)' },
                { value: 'C' as const, label: '中鋒組 (C)' },
              ].map((opt) => (
                <button
                  key={opt.value}
                  onClick={() => setPrPoolMode(opt.value)}
                  className={`px-3 py-1.5 rounded-lg text-xs font-bold transition-all ${
                    prPoolMode === opt.value
                      ? 'bg-[#00E676] text-slate-950 shadow font-black'
                      : 'text-gray-400 hover:text-white'
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>
            {prPoolMode !== 'all' && (
              <span className="text-[10px] font-mono text-[#00E676]">
                已切換為{prPrefix}輪替球員池重算 ({prPoolA.length} 人)
              </span>
            )}
          </div>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6 bg-[#0E1117] p-4 sm:p-5 rounded-2xl border border-[#30363D]">
          <div className="space-y-2">
            <div className="flex items-center space-x-2">
              <span className="w-2.5 h-2.5 rounded-full bg-[#FF9100]" />
              <span className="text-xs font-black text-[#FF9100] uppercase tracking-wider">
                球員 A 條件 (賽季 ➔ 球隊 ➔ 球員)
              </span>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
              <select
                value={stageA}
                onChange={(e) => setStageA(e.target.value)}
                className="bg-[#161B22] border border-[#30363D] text-white text-xs font-bold py-2 px-2.5 rounded-xl focus:outline-none focus:ring-1 focus:ring-[#FF9100]"
              >
                {STAGES.map((s) => (
                  <option key={s} value={s}>{s}</option>
                ))}
              </select>

              <select
                value={teamA}
                onChange={(e) => setTeamA(e.target.value)}
                className="bg-[#161B22] border border-[#30363D] text-white text-xs font-bold py-2 px-2.5 rounded-xl focus:outline-none focus:ring-1 focus:ring-[#FF9100]"
              >
                {teamsA.map((t) => (
                  <option key={t} value={t}>{t}</option>
                ))}
              </select>

              <select
                value={playerA}
                onChange={(e) => setPlayerA(e.target.value)}
                className="bg-[#161B22] border border-[#30363D] text-white text-xs font-bold py-2 px-2.5 rounded-xl focus:outline-none focus:ring-1 focus:ring-[#FF9100]"
              >
                {filteredPlayersA.map((p, idx) => (
                  <option key={`optA-${stageA}-${p.team_name}-${p.player_name}-${idx}`} value={p.player_name}>
                    {p.player_name} ({p.team_name})
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="space-y-2 lg:border-l lg:border-[#30363D] lg:pl-6">
            <div className="flex items-center space-x-2">
              <span className="w-2.5 h-2.5 rounded-full bg-[#00E676]" />
              <span className="text-xs font-black text-[#00E676] uppercase tracking-wider">
                球員 B 條件 (可留空單人展示)
              </span>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
              <select
                value={stageB}
                onChange={(e) => setStageB(e.target.value)}
                className="bg-[#161B22] border border-[#30363D] text-white text-xs font-bold py-2 px-2.5 rounded-xl focus:outline-none focus:ring-1 focus:ring-[#00E676]"
              >
                {STAGES.map((s) => (
                  <option key={s} value={s}>{s}</option>
                ))}
              </select>

              <select
                value={teamB}
                onChange={(e) => setTeamB(e.target.value)}
                className="bg-[#161B22] border border-[#30363D] text-white text-xs font-bold py-2 px-2.5 rounded-xl focus:outline-none focus:ring-1 focus:ring-[#00E676]"
              >
                {teamsB.map((t) => (
                  <option key={t} value={t}>{t}</option>
                ))}
              </select>

              <select
                value={playerB}
                onChange={(e) => setPlayerB(e.target.value)}
                className="bg-[#161B22] border border-[#30363D] text-white text-xs font-bold py-2 px-2.5 rounded-xl focus:outline-none focus:ring-1 focus:ring-[#00E676]"
              >
                <option value="">-- 不進行對比 (單人模式) --</option>
                {filteredPlayersB.map((p, idx) => (
                  <option key={`optB-${stageB}-${p.team_name}-${p.player_name}-${idx}`} value={p.player_name}>
                    {p.player_name} ({p.team_name})
                  </option>
                ))}
              </select>
            </div>
          </div>
        </div>
      </div>

      {/* ========== Tab 切換控制列 ========== */}
      <div className="flex items-center justify-center">
        <div className="inline-flex p-1.5 rounded-2xl bg-[#161B22] border border-[#30363D] shadow-xl space-x-2">
          <button
            onClick={() => setCardTab('overview')}
            className={`px-5 py-2.5 rounded-xl text-xs sm:text-sm font-black transition-all flex items-center space-x-2 ${
              cardTab === 'overview'
                ? 'bg-[#FF9100] text-black shadow-lg shadow-[#FF9100]/20'
                : 'text-gray-400 hover:text-white hover:bg-white/5'
            }`}
          >
            <span>📊 綜合戰力 (Overview)</span>
          </button>

          <button
            onClick={() => setCardTab('scoring')}
            className={`px-5 py-2.5 rounded-xl text-xs sm:text-sm font-black transition-all flex items-center space-x-2 ${
              cardTab === 'scoring'
                ? 'bg-cyan-500 text-black shadow-lg shadow-cyan-500/20'
                : 'text-gray-400 hover:text-white hover:bg-white/5'
            }`}
          >
            <span>🎯 得分情境與終結 (Scoring & Finishing)</span>
          </button>

          <button
            onClick={() => setCardTab('q4')}
            className={`px-5 py-2.5 rounded-xl text-xs sm:text-sm font-black transition-all flex items-center space-x-2 ${
              cardTab === 'q4'
                ? 'bg-emerald-500 text-black shadow-lg shadow-emerald-500/20'
                : 'text-gray-400 hover:text-white hover:bg-white/5'
            }`}
          >
            <span>⏱️ 末節決勝抗壓 (Q4 & Clutch)</span>
          </button>
        </div>
      </div>

      {cardTab === 'overview' ? (
        <div className="w-full">
          {playerB ? (
            <div className="flex flex-col xl:flex-row items-center justify-center gap-4 xl:gap-6 max-w-7xl mx-auto w-full">
              <div
                className="hidden xl:flex items-center justify-end w-56 2xl:w-64 shrink-0 cursor-pointer"
                onClick={() => handlePlayerNameClick(playerAName)}
              >
                <PlayerPortrait
                  playerName={playerAName}
                  stage={stageA}
                  overridePr={cohortBadgesA.GmSC}
                  overrideMetricLabel="GMSC"
                  overridePrefix={prPrefix}
                  poolLabel={`${prPrefix}輪替球員`}
                />
              </div>

              <div className="w-full sm:w-72 p-6 2xl:p-7 rounded-3xl border border-[#FF9100]/40 bg-[#161B22] shadow-xl flex flex-col justify-between shrink-0">
                <div className="space-y-4">
                  <div className="flex items-center justify-between pb-3 border-b border-[#21262D]">
                    <div className="flex items-center gap-2">
                      <span className="px-3 py-1 rounded-xl bg-[#FF9100]/20 text-[#FF9100] font-black text-xs tracking-wider">
                        球員 A
                      </span>
                      {infoA && (
                        <button
                          type="button"
                          onClick={() => setShowSingleShareModal(true)}
                          className="px-2 py-1 rounded-lg bg-[#FF9100]/15 hover:bg-[#FF9100]/30 text-[#FF9100] border border-[#FF9100]/40 text-[10px] font-black transition-colors cursor-pointer"
                          title="匯出球員 A 單人 4:5 圖卡"
                        >
                          📸 單人圖卡
                        </button>
                      )}
                    </div>
                    <span className="text-sm font-mono text-gray-400 font-bold whitespace-nowrap">
                      #{infoA?.jersey_number || '0'} • {infoA?.position || '-'}
                    </span>
                  </div>

                  <div>
                    <div className="text-xs font-mono text-amber-400 font-bold mb-1">
                      [{stageA}]
                    </div>
                    <h3
                      onClick={() => handlePlayerNameClick(playerAName)}
                      className="text-2xl font-black text-white tracking-tight cursor-pointer hover:text-[#FF9100] transition-colors"
                      title="點擊可展開下方總表查看即時排名"
                    >
                      {playerAName || <span className="inline-block h-7 w-28 rounded-lg bg-[#21262D] animate-pulse align-middle" />}
                    </h3>
                    <p className="text-xs text-gray-400 font-medium pt-1">
                      {infoA ? `${infoA.team_name} • ${infoA.identity}` : <span className="inline-block h-3.5 w-32 rounded bg-[#21262D] animate-pulse" />}
                    </p>

                    <div className="flex flex-wrap items-center gap-1.5 pt-2.5">
                      {archetypesA.map((b) => (
                        <span
                          key={b.id}
                          title={b.desc}
                          className={`px-2 py-0.5 rounded-lg text-[10px] font-bold border tracking-tight cursor-help transition-all shadow-sm ${b.bgClass} ${b.borderClass} ${b.textClass}`}
                        >
                          {b.name} <span className="opacity-70 font-mono text-[9px] font-normal">({b.enName})</span>
                        </span>
                      ))}
                    </div>
                  </div>
                </div>

                <div className="space-y-3 text-xs sm:text-sm font-mono pt-4">
                  <div className="flex justify-between items-center py-1.5 border-b border-[#21262D]">
                    <span className="text-gray-400 font-sans whitespace-nowrap">場均時間</span>
                    {infoA ? (
                      <span className="text-white font-bold whitespace-nowrap">{infoA.mpg} 分</span>
                    ) : (
                      <span className="h-4 w-16 rounded bg-[#21262D] animate-pulse" />
                    )}
                  </div>
                  <div className="flex justify-between items-center py-1.5 border-b border-[#21262D]">
                    <span className="text-gray-400 font-sans whitespace-nowrap">場均得分</span>
                    {infoA ? (
                      <div className="flex items-center">
                        <span className="text-[#FF9100] font-bold text-base whitespace-nowrap">{infoA.ppg}</span>
                        <PRTag pr={cohortBadgesA.PTS} prefix={prPrefix} />
                      </div>
                    ) : (
                      <span className="h-5 w-20 rounded bg-[#21262D] animate-pulse" />
                    )}
                  </div>
                  <div className="flex justify-between items-center py-1.5 border-b border-[#21262D]">
                    <span className="text-gray-400 font-sans whitespace-nowrap">
                      <StatTooltip statKey="TS%" align="left">真實命中率 TS%</StatTooltip>
                    </span>
                    {infoA ? (
                      <div className="flex items-center">
                        <span className="text-amber-300 font-bold whitespace-nowrap">
                          {formatPct100(infoA.ts_pct)}
                        </span>
                        <PRTag pr={cohortBadgesA['TS%']} prefix={prPrefix} />
                      </div>
                    ) : (
                      <span className="h-4 w-20 rounded bg-[#21262D] animate-pulse" />
                    )}
                  </div>
                  <div className="flex justify-between items-center py-1.5">
                    <span className="text-gray-400 font-sans whitespace-nowrap">
                      <StatTooltip statKey="GmSc" align="left">單場表現 GmSc</StatTooltip>
                    </span>
                    {infoA ? (
                      <div className="flex items-center">
                        <span className="text-white font-bold text-base whitespace-nowrap">{infoA.gmsc}</span>
                        <PRTag pr={cohortBadgesA.GmSC} prefix={prPrefix} />
                      </div>
                    ) : (
                      <span className="h-5 w-20 rounded bg-[#21262D] animate-pulse" />
                    )}
                  </div>
                </div>
              </div>

              <div className="w-full sm:w-[380px] 2xl:w-[420px] p-5 2xl:p-6 rounded-3xl border border-[#30363D] bg-[#161B22] shadow-2xl flex flex-col justify-between items-center shrink-0 min-h-[460px]">
                <div className="w-full flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-[#21262D]">
                  <span className="text-xs font-bold text-gray-400 flex items-center gap-1.5">
                    <Target className="w-3.5 h-3.5 text-[#FF9100]" /> 雷達維度模型
                  </span>
                  <div className="flex items-center gap-2">
                    {infoA && (
                      <button
                        type="button"
                        onClick={() => setShowSingleShareModal(true)}
                        className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-gradient-to-r from-[#FF9100] to-amber-500 hover:from-amber-400 hover:to-amber-500 text-slate-950 font-black text-xs shadow-md shadow-[#FF9100]/20 transition-all cursor-pointer"
                      >
                        <span>📸 生成球員圖卡</span>
                      </button>
                    )}
                    <div className="inline-flex p-0.5 rounded-lg bg-[#0E1117] border border-[#30363D]">
                    <button
                      onClick={() => setRadarMode('traditional')}
                      className={`px-2.5 py-1 rounded-md text-[11px] font-bold transition-all ${
                        radarMode === 'traditional'
                          ? 'bg-[#FF9100] text-black shadow-sm'
                          : 'text-gray-400 hover:text-white'
                      }`}
                    >
                      傳統基礎
                    </button>
                    <button
                      onClick={() => setRadarMode('situational')}
                      className={`px-2.5 py-1 rounded-md text-[11px] font-bold transition-all ${
                        radarMode === 'situational'
                          ? 'bg-purple-500 text-white shadow-sm'
                          : 'text-gray-400 hover:text-white'
                      }`}
                    >
                      情境高階
                    </button>
                    </div>
                  </div>
                </div>

                <div className="w-full flex items-center justify-center space-x-4 text-xs font-bold pt-2 pb-1">
                  <div className="flex items-center space-x-1.5 text-[#FF9100] whitespace-nowrap">
                    <span className="w-2.5 h-2.5 rounded-full bg-[#FF9100] flex-shrink-0" />
                    <span className="font-black text-sm">{playerAName}</span>
                    <span className="text-[11px] opacity-75 font-mono">({stageA.slice(2, 9)})</span>
                  </div>

                  <span className="text-gray-500 font-mono font-bold text-xs">VS</span>

                  <div className="flex items-center space-x-1.5 text-[#00E676] whitespace-nowrap">
                    <span className="w-2.5 h-2.5 rounded-full bg-[#00E676] flex-shrink-0" />
                    <span className="font-black text-sm">{playerBName}</span>
                    <span className="text-[11px] opacity-75 font-mono">({stageB.slice(2, 9)})</span>
                  </div>
                </div>

                <div className="w-full flex-1 flex items-center justify-center py-2 relative">
                  {radarMode === 'traditional' && !tradRadarA ? (
                    <div className="w-full max-w-[300px] aspect-square rounded-full border-2 border-dashed border-[#30363D] bg-[#0E1117]/60 animate-pulse flex flex-col items-center justify-center gap-2">
                      <div className="w-20 h-20 rounded-full bg-[#21262D]" />
                      <span className="text-xs text-gray-500 font-medium">載入雷達維度模型中...</span>
                    </div>
                  ) : (
                    <>
                      {radarMode === 'situational' && situationsLoading && (
                        <span className="absolute top-2 right-2 px-2 py-0.5 rounded-md bg-purple-500/20 text-purple-300 text-[10px] font-bold animate-pulse">
                          同步情境進階數據中...
                        </span>
                      )}
                      <svg viewBox="0 0 400 400" className="w-full max-w-[320px] sm:max-w-[350px] h-auto select-none">
                    {[0.25, 0.5, 0.75, 1.0].map((scale) => {
                      const points = currentDims
                        .map((_, i) => {
                          const angle = (Math.PI / 3) * i - Math.PI / 2;
                          const r = radius * scale;
                          return `${center + r * Math.cos(angle)},${center + r * Math.sin(angle)}`;
                        })
                        .join(' ');
                      return (
                        <polygon
                          key={scale}
                          points={points}
                          fill="none"
                          stroke="#30363D"
                          strokeWidth="1"
                          strokeDasharray={scale === 1 ? 'none' : '3 3'}
                        />
                      );
                    })}

                    {currentDims.map((_, i) => {
                      const angle = (Math.PI / 3) * i - Math.PI / 2;
                      const x = center + radius * Math.cos(angle);
                      const y = center + radius * Math.sin(angle);
                      return (
                        <line
                          key={i}
                          x1={center}
                          y1={center}
                          x2={x}
                          y2={y}
                          stroke="#30363D"
                          strokeWidth="1"
                        />
                      );
                    })}

                    {polyA && (
                      <polygon
                        points={polyA}
                        fill="#FF9100"
                        fillOpacity="0.32"
                        stroke="#FF9100"
                        strokeWidth="2.5"
                      />
                    )}

                    {polyB && (
                      <polygon
                        points={polyB}
                        fill="#00E676"
                        fillOpacity="0.32"
                        stroke="#00E676"
                        strokeWidth="2.5"
                      />
                    )}

                    {currentDims.map((d, i) => {
                      const angle = (Math.PI / 3) * i - Math.PI / 2;
                      const lx = center + (radius + 26) * Math.cos(angle);
                      const ly = center + (radius + 18) * Math.sin(angle);
                      return (
                        <text
                          key={d.key}
                          x={lx}
                          y={ly + 4}
                          fill={radarMode === 'situational' ? '#C084FC' : '#94A3B8'}
                          fontSize="11"
                          fontWeight="bold"
                          textAnchor="middle"
                        >
                          {d.label.split(' ')[0]}
                        </text>
                      );
                    })}
                  </svg>
                    </>
                  )}
                </div>
              </div>

              <div className="w-full sm:w-72 p-6 2xl:p-7 rounded-3xl border border-[#00E676]/40 bg-[#161B22] shadow-xl flex flex-col justify-between shrink-0">
                <div className="space-y-4">
                  <div className="flex items-center justify-between pb-3 border-b border-[#21262D]">
                    <span className="px-3 py-1 rounded-xl bg-[#00E676]/20 text-[#00E676] font-black text-xs tracking-wider">
                      球員 B
                    </span>
                    <span className="text-sm font-mono text-gray-400 font-bold whitespace-nowrap">
                      #{infoB?.jersey_number || '0'} • {infoB?.position || '-'}
                    </span>
                  </div>

                  <div>
                    <div className="text-xs font-mono text-emerald-400 font-bold mb-1">
                      [{stageB}]
                    </div>
                    <h3
                      onClick={() => handlePlayerNameClick(playerBName)}
                      className="text-2xl font-black text-white tracking-tight cursor-pointer hover:text-[#00E676] transition-colors"
                      title="點擊可展開下方總表查看即時排名"
                    >
                      {playerBName || <span className="inline-block h-7 w-28 rounded-lg bg-[#21262D] animate-pulse align-middle" />}
                    </h3>
                    <p className="text-xs text-gray-400 font-medium pt-1">
                      {infoB ? `${infoB.team_name} • ${infoB.identity}` : <span className="inline-block h-3.5 w-32 rounded bg-[#21262D] animate-pulse" />}
                    </p>

                    <div className="flex flex-wrap items-center gap-1.5 pt-2.5">
                      {archetypesB.map((b) => (
                        <span
                          key={b.id}
                          title={b.desc}
                          className={`px-2 py-0.5 rounded-lg text-[10px] font-bold border tracking-tight cursor-help transition-all shadow-sm ${b.bgClass} ${b.borderClass} ${b.textClass}`}
                        >
                          {b.name} <span className="opacity-70 font-mono text-[9px] font-normal">({b.enName})</span>
                        </span>
                      ))}
                    </div>
                  </div>
                </div>

                <div className="space-y-3 text-xs sm:text-sm font-mono pt-4">
                  <div className="flex justify-between items-center py-1.5 border-b border-[#21262D]">
                    <span className="text-gray-400 font-sans whitespace-nowrap">場均時間</span>
                    {infoB ? (
                      <span className="text-white font-bold whitespace-nowrap">{infoB.mpg} 分</span>
                    ) : (
                      <span className="h-4 w-16 rounded bg-[#21262D] animate-pulse" />
                    )}
                  </div>
                  <div className="flex justify-between items-center py-1.5 border-b border-[#21262D]">
                    <span className="text-gray-400 font-sans whitespace-nowrap">場均得分</span>
                    {infoB ? (
                      <div className="flex items-center">
                        <span className="text-[#00E676] font-bold text-base whitespace-nowrap">{infoB.ppg}</span>
                        <PRTag pr={cohortBadgesB.PTS} prefix={prPrefix} />
                      </div>
                    ) : (
                      <span className="h-5 w-20 rounded bg-[#21262D] animate-pulse" />
                    )}
                  </div>
                  <div className="flex justify-between items-center py-1.5 border-b border-[#21262D]">
                    <span className="text-gray-400 font-sans whitespace-nowrap">
                      <StatTooltip statKey="TS%" align="left">真實命中率 TS%</StatTooltip>
                    </span>
                    {infoB ? (
                      <div className="flex items-center">
                        <span className="text-emerald-300 font-bold whitespace-nowrap">
                          {formatPct100(infoB.ts_pct)}
                        </span>
                        <PRTag pr={cohortBadgesB['TS%']} prefix={prPrefix} />
                      </div>
                    ) : (
                      <span className="h-4 w-20 rounded bg-[#21262D] animate-pulse" />
                    )}
                  </div>
                  <div className="flex justify-between items-center py-1.5">
                    <span className="text-gray-400 font-sans whitespace-nowrap">
                      <StatTooltip statKey="GmSc" align="left">單場表現 GmSc</StatTooltip>
                    </span>
                    {infoB ? (
                      <div className="flex items-center">
                        <span className="text-white font-bold text-base whitespace-nowrap">{infoB.gmsc}</span>
                        <PRTag pr={cohortBadgesB.GmSC} prefix={prPrefix} />
                      </div>
                    ) : (
                      <span className="h-5 w-20 rounded bg-[#21262D] animate-pulse" />
                    )}
                  </div>
                </div>
              </div>

              <div
                className="hidden xl:flex items-center justify-start w-56 2xl:w-64 shrink-0 cursor-pointer"
                onClick={() => handlePlayerNameClick(playerBName)}
              >
                <PlayerPortrait
                  playerName={playerBName}
                  stage={stageB}
                  isRightSide
                  overridePr={cohortBadgesB.GmSC}
                  overrideMetricLabel="GMSC"
                  overridePrefix={prPrefix}
                  poolLabel={`${prPrefix}輪替球員`}
                />
              </div>
            </div>
          ) : (
            <div className="flex flex-col lg:flex-row items-center lg:items-stretch justify-center gap-8 max-w-6xl mx-auto">
              <div
                className="flex-shrink-0 flex items-center justify-center cursor-pointer"
                onClick={() => handlePlayerNameClick(playerAName)}
              >
                <PlayerPortrait
                  playerName={playerAName}
                  stage={stageA}
                  overridePr={cohortBadgesA.GmSC}
                  overrideMetricLabel="GMSC"
                  overridePrefix={prPrefix}
                  poolLabel={`${prPrefix}輪替球員`}
                />
              </div>

              <div className="w-full lg:w-80 p-7 rounded-3xl border border-[#FF9100]/40 bg-[#161B22] shadow-xl flex flex-col justify-between">
                <div className="space-y-5">
                  <div className="flex items-center justify-between pb-3 border-b border-[#21262D]">
                    <span className="px-3 py-1 rounded-xl bg-[#FF9100]/20 text-[#FF9100] font-black text-xs tracking-wider">
                      選手檔案
                    </span>
                    <span className="text-sm font-mono text-gray-400 font-bold whitespace-nowrap">
                      #{infoA?.jersey_number || '0'} • {infoA?.position || '-'}
                    </span>
                  </div>

                  <div>
                    <div className="text-xs font-mono text-amber-400 font-bold mb-1">
                      [{stageA}]
                    </div>
                    <h3
                      onClick={() => handlePlayerNameClick(playerAName)}
                      className="text-3xl font-black text-white tracking-tight cursor-pointer hover:text-[#FF9100] transition-colors"
                      title="點擊可展開下方總表查看即時排名"
                    >
                      {playerAName || <span className="inline-block h-8 w-32 rounded-lg bg-[#21262D] animate-pulse align-middle" />}
                    </h3>
                    <p className="text-xs text-gray-400 font-medium pt-1">
                      {infoA ? `${infoA.team_name} • ${infoA.identity}` : <span className="inline-block h-3.5 w-36 rounded bg-[#21262D] animate-pulse" />}
                    </p>

                    <div className="flex flex-wrap items-center gap-1.5 pt-3">
                      {archetypesA.map((b) => (
                        <span
                          key={b.id}
                          title={b.desc}
                          className={`px-2.5 py-1 rounded-lg text-[11px] font-bold border tracking-tight cursor-help transition-all shadow-sm ${b.bgClass} ${b.borderClass} ${b.textClass}`}
                        >
                          {b.name} <span className="opacity-70 font-mono text-[9px] font-normal">({b.enName})</span>
                        </span>
                      ))}
                    </div>
                  </div>
                </div>

                <div className="space-y-3 text-xs sm:text-sm font-mono pt-4">
                  <div className="flex justify-between items-center py-1.5 border-b border-[#21262D]">
                    <span className="text-gray-400 font-sans whitespace-nowrap">場均時間</span>
                    {infoA ? (
                      <span className="text-white font-bold whitespace-nowrap">{infoA.mpg} 分</span>
                    ) : (
                      <span className="h-4 w-16 rounded bg-[#21262D] animate-pulse" />
                    )}
                  </div>
                  <div className="flex justify-between items-center py-1.5 border-b border-[#21262D]">
                    <span className="text-gray-400 font-sans whitespace-nowrap">場均得分</span>
                    {infoA ? (
                      <div className="flex items-center">
                        <span className="text-[#FF9100] font-bold text-base whitespace-nowrap">{infoA.ppg}</span>
                        <PRTag pr={cohortBadgesA.PTS} prefix={prPrefix} />
                      </div>
                    ) : (
                      <span className="h-5 w-20 rounded bg-[#21262D] animate-pulse" />
                    )}
                  </div>
                  <div className="flex justify-between items-center py-1.5 border-b border-[#21262D]">
                    <span className="text-gray-400 font-sans whitespace-nowrap">
                      <StatTooltip statKey="TS%" align="left">真實命中率 TS%</StatTooltip>
                    </span>
                    {infoA ? (
                      <div className="flex items-center">
                        <span className="text-amber-300 font-bold whitespace-nowrap">
                          {formatPct100(infoA.ts_pct)}
                        </span>
                        <PRTag pr={cohortBadgesA['TS%']} prefix={prPrefix} />
                      </div>
                    ) : (
                      <span className="h-4 w-20 rounded bg-[#21262D] animate-pulse" />
                    )}
                  </div>
                  <div className="flex justify-between items-center py-1.5">
                    <span className="text-gray-400 font-sans whitespace-nowrap">
                      <StatTooltip statKey="GmSc" align="left">單場表現 GmSc</StatTooltip>
                    </span>
                    {infoA ? (
                      <div className="flex items-center">
                        <span className="text-white font-bold text-base whitespace-nowrap">{infoA.gmsc}</span>
                        <PRTag pr={cohortBadgesA.GmSC} prefix={prPrefix} />
                      </div>
                    ) : (
                      <span className="h-5 w-20 rounded bg-[#21262D] animate-pulse" />
                    )}
                  </div>
                </div>
              </div>

              <div className="flex-1 w-full max-w-xl p-6 sm:p-7 rounded-3xl border border-[#30363D] bg-[#161B22] shadow-2xl flex flex-col justify-between items-center min-h-[460px]">
                <div className="w-full flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-[#21262D]">
                  <span className="text-xs font-bold text-gray-400 flex items-center gap-1.5">
                    <Target className="w-3.5 h-3.5 text-[#FF9100]" /> 雷達維度模型
                  </span>
                  <div className="flex items-center gap-2">
                    {infoA && (
                      <button
                        type="button"
                        onClick={() => setShowSingleShareModal(true)}
                        className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-gradient-to-r from-[#FF9100] to-amber-500 hover:from-amber-400 hover:to-amber-500 text-slate-950 font-black text-xs shadow-md shadow-[#FF9100]/20 transition-all cursor-pointer"
                      >
                        <span>📸 生成球員圖卡</span>
                      </button>
                    )}
                    <div className="inline-flex p-0.5 rounded-lg bg-[#0E1117] border border-[#30363D]">
                    <button
                      onClick={() => setRadarMode('traditional')}
                      className={`px-3 py-1 rounded-md text-xs font-bold transition-all ${
                        radarMode === 'traditional'
                          ? 'bg-[#FF9100] text-black shadow-sm'
                          : 'text-gray-400 hover:text-white'
                      }`}
                    >
                      傳統基礎六維
                    </button>
                    <button
                      onClick={() => setRadarMode('situational')}
                      className={`px-3 py-1 rounded-md text-xs font-bold transition-all ${
                        radarMode === 'situational'
                          ? 'bg-purple-500 text-white shadow-sm'
                          : 'text-gray-400 hover:text-white'
                      }`}
                    >
                      情境高階六維
                    </button>
                    </div>
                  </div>
                </div>

                <div className="flex items-center space-x-2 text-xs sm:text-sm font-bold pt-2 pb-1 text-[#FF9100] whitespace-nowrap">
                  <span className="w-3 h-3 rounded-full bg-[#FF9100]" />
                  <span className="font-black text-sm">{playerAName}</span>
                  <span className="text-[11px] opacity-75 font-mono">({stageA.slice(2, 9)})</span>
                </div>

                <div className="w-full flex-1 flex items-center justify-center py-2 relative">
                  {radarMode === 'traditional' && !tradRadarA ? (
                    <div className="w-full max-w-[320px] aspect-square rounded-full border-2 border-dashed border-[#30363D] bg-[#0E1117]/60 animate-pulse flex flex-col items-center justify-center gap-2">
                      <div className="w-24 h-24 rounded-full bg-[#21262D]" />
                      <span className="text-xs text-gray-500 font-medium">載入雷達維度模型中...</span>
                    </div>
                  ) : (
                    <>
                      {radarMode === 'situational' && situationsLoading && (
                        <span className="absolute top-2 right-2 px-2 py-0.5 rounded-md bg-purple-500/20 text-purple-300 text-[10px] font-bold animate-pulse">
                          同步情境進階數據中...
                        </span>
                      )}
                      <svg viewBox="0 0 400 400" className="w-full max-w-[380px] h-auto select-none">
                    {[0.25, 0.5, 0.75, 1.0].map((scale) => {
                      const points = currentDims
                        .map((_, i) => {
                          const angle = (Math.PI / 3) * i - Math.PI / 2;
                          const r = radius * scale;
                          return `${center + r * Math.cos(angle)},${center + r * Math.sin(angle)}`;
                        })
                        .join(' ');
                      return (
                        <polygon
                          key={scale}
                          points={points}
                          fill="none"
                          stroke="#30363D"
                          strokeWidth="1"
                          strokeDasharray={scale === 1 ? 'none' : '3 3'}
                        />
                      );
                    })}

                    {currentDims.map((_, i) => {
                      const angle = (Math.PI / 3) * i - Math.PI / 2;
                      const x = center + radius * Math.cos(angle);
                      const y = center + radius * Math.sin(angle);
                      return (
                        <line
                          key={i}
                          x1={center}
                          y1={center}
                          x2={x}
                          y2={y}
                          stroke="#30363D"
                          strokeWidth="1"
                        />
                      );
                    })}

                    {polyA && (
                      <polygon
                        points={polyA}
                        fill="#FF9100"
                        fillOpacity="0.32"
                        stroke="#FF9100"
                        strokeWidth="2.5"
                      />
                    )}

                    {currentDims.map((d, i) => {
                      const angle = (Math.PI / 3) * i - Math.PI / 2;
                      const lx = center + (radius + 26) * Math.cos(angle);
                      const ly = center + (radius + 18) * Math.sin(angle);
                      return (
                        <text
                          key={d.key}
                          x={lx}
                          y={ly + 4}
                          fill={radarMode === 'situational' ? '#C084FC' : '#94A3B8'}
                          fontSize="11"
                          fontWeight="bold"
                          textAnchor="middle"
                        >
                          {d.label.split(' ')[0]}
                        </text>
                      );
                    })}
                  </svg>
                    </>
                  )}
                </div>
              </div>
            </div>
          )}
        </div>
      ) : (
        /* ========== Tab 2 & 3: 得分情境 或 末節抗壓 ========== */
        <div className="w-full">
          {playerB ? (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
              <div className="space-y-3">
                <div className="flex items-center space-x-2 border-b border-[#FF9100]/30 pb-2">
                  <span className="w-3 h-3 rounded-full bg-[#FF9100]" />
                  <span 
                    onClick={() => handlePlayerNameClick(playerAName)}
                    className="font-black text-white text-base cursor-pointer hover:text-[#FF9100] transition-colors"
                    title="點擊展開下方專題榜單查看即時排名"
                  >
                    {playerAName}
                  </span>
                  <span className="text-xs text-amber-400 font-mono">({stageA})</span>
                </div>
                <PlayerSituationsTab activeTab={cardTab} data={sitPlayerA} prBadges={sitPrBadgesA} prPrefix={prPrefix} />
              </div>

              <div className="space-y-3">
                <div className="flex items-center space-x-2 border-b border-[#00E676]/30 pb-2">
                  <span className="w-3 h-3 rounded-full bg-[#00E676]" />
                  <span 
                    onClick={() => handlePlayerNameClick(playerBName)}
                    className="font-black text-white text-base cursor-pointer hover:text-[#00E676] transition-colors"
                    title="點擊展開下方專題榜單查看即時排名"
                  >
                    {playerBName}
                  </span>
                  <span className="text-xs text-emerald-400 font-mono">({stageB})</span>
                </div>
                <PlayerSituationsTab activeTab={cardTab} data={sitPlayerB} prBadges={sitPrBadgesB} prPrefix={prPrefix} />
              </div>
            </div>
          ) : (
            <div className="max-w-4xl mx-auto space-y-3">
              <div className="flex items-center justify-between border-b border-[#30363D] pb-3">
                <div className="flex items-center space-x-2">
                  <span className="w-3 h-3 rounded-full bg-[#FF9100]" />
                  <span 
                    onClick={() => handlePlayerNameClick(playerAName)}
                    className="font-black text-white text-lg cursor-pointer hover:text-[#FF9100] transition-colors"
                    title="點擊展開下方專題榜單查看即時排名"
                  >
                    {playerAName}
                  </span>
                  <span className="text-xs text-gray-400 font-mono">#{cardA?.player_info.jersey_number || '0'} • {cardA?.player_info.team_name}</span>
                </div>
                <span className="text-xs px-2.5 py-1 rounded-full bg-amber-500/10 text-amber-400 font-mono border border-amber-500/20">
                  {stageA}
                </span>
              </div>
              <PlayerSituationsTab activeTab={cardTab} data={sitPlayerA} prBadges={sitPrBadgesA} prPrefix={prPrefix} />
            </div>
          )}
        </div>
      )}

      {cardTab === 'overview' && (
        <section className="space-y-4">
          <div className={`${playerB ? 'w-full' : 'max-w-2xl mx-auto'} flex items-center justify-between`}>
            <h3 className="text-xl font-black text-white flex items-center space-x-2">
              <Swords className="w-5 h-5 text-[#FF9100]" />
              <span>
                {playerB
                  ? 'Tale of the Tape • 雙雄正面對決數據表'
                  : `${playerAName} • 進階攻守數據細項`}
              </span>
            </h3>
            {playerB ? (
              infoA && infoB && (
                <button
                  type="button"
                  onClick={() => setShowCompareShareModal(true)}
                  className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-gradient-to-r from-[#FF9100] to-amber-500 hover:from-amber-400 hover:to-amber-500 text-slate-950 font-black text-xs shadow-lg shadow-[#FF9100]/20 transition-all cursor-pointer"
                >
                  <span>📸 生成對決圖卡</span>
                </button>
              )
            ) : (
              <span className="text-xs text-gray-400 font-mono">
                {stageA}
              </span>
            )}
          </div>

          {playerB ? (
            <div className="overflow-x-auto rounded-3xl border border-[#30363D] bg-[#161B22] shadow-xl">
              <table className="w-full text-center text-xs sm:text-sm whitespace-nowrap">
                <thead className="bg-[#0E1117] text-gray-400 uppercase font-mono tracking-wider border-b border-[#30363D]">
                  <tr>
                    <th className="py-3.5 px-6 font-bold text-[#FF9100] text-base w-2/5">
                      {playerAName} ({stageA.slice(2, 9)})
                    </th>
                    <th className="py-3.5 px-4 font-bold text-white text-xs w-1/5">指標項目</th>
                    <th className="py-3.5 px-6 font-bold text-[#00E676] text-base w-2/5">
                      {playerBName} ({stageB.slice(2, 9)})
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#21262D] font-mono">
                  {compareList.map((item, idx) => {
                    const numA = item.valA !== undefined && item.valA !== null ? Number(item.valA) : NaN;
                    const numB = item.valB !== undefined && item.valB !== null ? Number(item.valB) : NaN;
                    const hasA = Number.isFinite(numA);
                    const hasB = Number.isFinite(numB);
                    const a = hasA ? numA : 0;
                    const b = hasB ? numB : 0;
                    const aWins = hasA && hasB && (item.lowerIsBetter ? a < b : a > b);
                    const bWins = hasA && hasB && (item.lowerIsBetter ? b < a : b > a);

                    return (
                      <tr key={idx} className="hover:bg-[#21262D]/60 transition-colors">
                        <td
                          className={`py-3.5 px-6 text-right font-black ${
                            aWins ? 'text-[#FF9100] bg-[#FF9100]/10 text-base' : 'text-gray-300'
                          }`}
                        >
                          <span className="inline-flex items-center">
                            {hasA ? item.format(numA) : '-'}
                            <PRTag pr={item.prA} prefix={prPrefix} />
                          </span>
                        </td>
                        <td className="py-3.5 px-4 text-gray-400 font-sans font-bold text-xs">
                          {item.label}
                        </td>
                        <td
                          className={`py-3.5 px-6 text-left font-black ${
                            bWins ? 'text-[#00E676] bg-[#00E676]/10 text-base' : 'text-gray-300'
                          }`}
                        >
                          <span className="inline-flex items-center">
                            {hasB ? item.format(numB) : '-'}
                            <PRTag pr={item.prB} prefix={prPrefix} />
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="max-w-2xl mx-auto rounded-3xl border border-[#30363D] bg-[#161B22] shadow-2xl overflow-hidden">
              <div className="bg-[#0E1117] py-3.5 px-6 border-b border-[#30363D] flex justify-between items-center">
                <span className="text-sm font-black text-white">指標項目</span>
                <span className="text-sm font-black text-[#FF9100] font-mono">
                  {playerAName} 數據表現
                </span>
              </div>
              <table className="w-full text-left text-sm whitespace-nowrap">
                <tbody className="divide-y divide-[#21262D]">
                  {compareList.map((item, idx) => (
                    <tr key={idx} className="hover:bg-[#21262D]/40 transition-colors">
                      <td className="py-3 px-6 text-gray-300 font-medium">
                        {item.label}
                      </td>
                      <td className="py-3 px-6 text-right font-mono font-black text-white text-base">
                        <div className="inline-flex items-center justify-end">
                          {item.valA !== undefined && item.valA !== null && Number.isFinite(Number(item.valA))
                            ? item.format(Number(item.valA))
                            : '-'}
                          <PRTag pr={item.prA} prefix={prPrefix} />
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      <section className={`grid grid-cols-1 ${playerB ? 'md:grid-cols-2' : 'md:grid-cols-2 max-w-4xl mx-auto'} gap-6 pt-2`}>
        <div className="p-6 rounded-3xl border border-[#FF9100]/30 bg-[#161B22] shadow-xl space-y-4">
          <div className="flex items-center space-x-2">
            <span className="w-3 h-3 rounded-full bg-[#FF9100]" />
            <h4 className="text-base font-black text-white">
              {playerAName} • 體系定位與球探特徵 ({stageA})
            </h4>
          </div>

          <div className="space-y-3 text-xs sm:text-sm">
            <div className="p-4 rounded-2xl bg-[#0E1117] border border-[#21262D]">
              <span className="text-[#FF9100] font-bold block mb-1">🎯 投籃熱區與進攻特徵</span>
              <p className="text-gray-300 whitespace-normal break-words leading-relaxed">
                {cardA?.player_info.shot_chart_desc || '尚無該球員熱區詳細記錄'}
              </p>
            </div>
            <div className="p-4 rounded-2xl bg-[#0E1117] border border-[#21262D]">
              <span className="text-gray-400 font-bold block mb-1">📝 賽季表現重點與備註</span>
              <p className="text-gray-300 whitespace-normal break-words leading-relaxed">
                {cardA?.player_info.season_notes || '尚無表現重點記錄'}
              </p>
            </div>
          </div>
        </div>

        {playerB ? (
          <div className="p-6 rounded-3xl border border-[#00E676]/30 bg-[#161B22] shadow-xl space-y-4">
            <div className="flex items-center space-x-2">
              <span className="w-3 h-3 rounded-full bg-[#00E676]" />
              <h4 className="text-base font-black text-white">
                {playerBName} • 體系定位與球探特徵 ({stageB})
              </h4>
            </div>

            <div className="space-y-3 text-xs sm:text-sm">
              <div className="p-4 rounded-2xl bg-[#0E1117] border border-[#21262D]">
                <span className="text-[#00E676] font-bold block mb-1">🎯 投籃熱區與進攻特徵</span>
                <p className="text-gray-300 whitespace-normal break-words leading-relaxed">
                  {cardB?.player_info.shot_chart_desc || '尚無該球員熱區詳細記錄'}
                </p>
              </div>
              <div className="p-4 rounded-2xl bg-[#0E1117] border border-[#21262D]">
                <span className="text-gray-400 font-bold block mb-1">📝 賽季表現重點與備註</span>
                <p className="text-gray-300 whitespace-normal break-words leading-relaxed">
                  {cardB?.player_info.season_notes || '尚無表現重點記錄'}
                </p>
              </div>
            </div>
          </div>
        ) : (
          <div className="p-6 rounded-3xl border border-[#30363D] bg-[#161B22] shadow-xl space-y-4 flex flex-col justify-between">
            <div className="space-y-2">
              <div className="flex items-center space-x-2">
                <span className="w-3 h-3 rounded-full bg-sky-400" />
                <h4 className="text-base font-black text-white">
                  四象限戰術定位評析
                </h4>
              </div>
              <div className="p-4 rounded-2xl bg-[#0E1117] border border-[#21262D]">
                <span className="text-sky-400 font-bold block mb-1">
                  {cardA?.player_info.quadrant_label || '象限分群'}
                </span>
                <p className="text-xs text-gray-400 leading-relaxed">
                  基於 USG% (球權使用率 {cardA?.player_info.usg_pct}%) 與 TS% (真實命中率 {cardA?.player_info.ts_pct}%) 的雙維度綜合判定。
                </p>
              </div>
            </div>

            <div className="p-4 rounded-2xl bg-amber-500/10 border border-amber-500/20 text-xs text-amber-300 leading-relaxed">
              💡 提示：若想觀察球員的成長曲線或同位置競爭力，可直接在上方「球員 B 條件」選取對手或其過去賽季進行跨季對比。
            </div>
          </div>
        )}
      </section>

      {/* ========== 進階專題排行榜 ========== */}
      {stageA === '2026-2027 例行賽' && (
        <section id="situations-leaderboard-section" className="pt-8">
          <PlayerSituationsLeaderboard
            situationsData={situationsData}
            selectedPlayerName={playerAName}
            isOpen={isSituationsOpen}
            setIsOpen={setIsSituationsOpen}
            metric={situationsMetric}
            setMetric={setSituationsMetric}
            focusedPlayer={focusedSituationPlayer}
            poolMode={prPoolMode}
            identityMap={identityMapForLeaderboard}
            stage={stageA}
            onSelectPlayer={(name, team) => {
              if (teamsA.includes(team)) {
                setTeamA(team);
              }
              setPlayerA(name);
              setFocusedSituationPlayer(name);
            }}
          />
        </section>
      )}

      {/* ========== 最底部：全聯盟球員 PR 排行榜 ========== */}
      <section className="pt-8">
        <div className="rounded-3xl border border-[#30363D] bg-[#161B22] shadow-2xl overflow-hidden transition-all">
          <button
            onClick={() => setIsRankingsOpen(!isRankingsOpen)}
            className="w-full px-6 py-5 flex items-center justify-between bg-[#0E1117] hover:bg-[#12161F] transition-colors border-b border-[#30363D]"
          >
            <div className="flex items-center gap-3">
              <span className="w-3 h-3 rounded-full bg-[#FF9100] animate-pulse" />
              <div className="flex items-center flex-wrap gap-2">
                <h3 className="text-lg font-black text-white tracking-wide">
                  {prPoolMode === 'all' ? '全聯盟' : `全聯盟${prPrefix}`}輪替球員 PR 排名總表 (Box Score)
                </h3>
                <span className="text-xs px-2.5 py-0.5 rounded-full bg-white/10 text-gray-300 font-mono font-normal">
                  {rankingList.length > 0 ? `${rankingList.length} 位達標球員` : '載入中...'}
                </span>
                <span className="text-[11px] px-2 py-0.5 rounded-full bg-gray-800/80 text-gray-400 font-mono border border-gray-700/60">
                  達標標準：出賽達標 且 場均時間 ≥ {prData?.meta?.min_mpg || 8.0} 分鐘
                </span>
              </div>
            </div>
            <div className="flex items-center gap-2 text-xs font-bold text-gray-400 hover:text-white transition-colors">
              <span>{isRankingsOpen ? '收合總表' : '展開完整列表 (點選球員可置頂分析)'}</span>
              {isRankingsOpen ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
            </div>
          </button>

          {isRankingsOpen && (
            <div className="p-4 sm:p-6 overflow-x-auto max-h-[600px] overflow-y-auto relative">
              <div className="text-xs text-gray-400 pb-3 font-mono flex items-center justify-between">
                <span>篩選門檻：按各隊進度出賽達標 且 場均時間 ≥ {prData?.meta?.min_mpg || 8.0} 分鐘</span>
                <span className="text-amber-400/80">依綜合戰力 GmSc 降序排列 • 點擊任一行可切換為球員 A</span>
              </div>
              <table className="w-full text-left text-xs font-mono border-collapse whitespace-nowrap">
                <thead className="sticky top-0 z-30 bg-[#0E1117] border-b-2 border-[#30363D] shadow-lg">
                  <tr className="text-xs font-black tracking-wider uppercase">
                    <th className="py-3.5 px-3 text-slate-400">#</th>
                    <th className="py-3.5 px-3 font-sans text-white">球員</th>
                    <th className="py-3.5 px-3 font-sans text-slate-200">球隊</th>
                    <th className="py-3.5 px-3 text-center text-amber-400 font-extrabold">出賽</th>
                    <th className="py-3.5 px-3 text-center text-slate-200 font-extrabold">場均時間</th>
                    <th className="py-3.5 px-3 text-right text-white font-black">得分 (PTS)</th>
                    <th className="py-3.5 px-3 text-right text-white font-black">籃板 (REB)</th>
                    <th className="py-3.5 px-3 text-right text-white font-black">助攻 (AST)</th>
                    <th className="py-3.5 px-3 text-right text-amber-300 font-black">
                      <StatTooltip statKey="TS%" align="right">真實命中 (TS%)</StatTooltip>
                    </th>
                    <th className="py-3.5 px-3 text-right text-[#FF9100] font-black">
                      <StatTooltip statKey="GmSc" align="right">單場表現 (GmSc)</StatTooltip>
                    </th>
                  </tr>
                </thead>

                <tbody className="divide-y divide-[#21262D]">
                  {rankingList.map((p) => {
                    const isTarget = focusedPlayer === p.name || playerAName === p.name;
                    return (
                      <tr
                        key={`pr-row-${p.name}`}
                        id={`pr-row-${p.name}`}
                        onClick={() => handleSelectFromRankings(p)}
                        className={`transition-colors cursor-pointer group ${
                          isTarget
                            ? 'bg-[#FF9100]/20 hover:bg-[#FF9100]/25'
                            : 'hover:bg-white/[0.04]'
                        }`}
                      >
                        <td className="py-3 px-3 text-gray-500 group-hover:text-amber-400 font-bold">
                          {p.rank}
                        </td>
                        <td className="py-3 px-3 font-sans">
                          <span className="font-bold text-white text-sm group-hover:text-[#FF9100] transition-colors">
                            {p.name}
                          </span>
                          {p.jersey_number && (
                            <span className="ml-1.5 text-xs text-gray-500 font-mono">
                              #{p.jersey_number}
                            </span>
                          )}
                        </td>
                        <td className="py-3 px-3 font-sans text-gray-400">{p.team_name}</td>
                        <td className="py-3 px-3 text-center text-gray-300">{p.games_played}</td>
                        <td className="py-3 px-3 text-center text-gray-300">{p.mpg} 分</td>

                        <td className="py-3 px-3 text-right">
                          <span className="text-white font-bold">{p.badges?.PTS?.val ?? '-'}</span>
                          <PRTag pr={p.badges?.PTS?.pr} />
                        </td>

                        <td className="py-3 px-3 text-right">
                          <span className="text-white font-bold">{p.badges?.REB?.val ?? '-'}</span>
                          <PRTag pr={p.badges?.REB?.pr} />
                        </td>

                        <td className="py-3 px-3 text-right">
                          <span className="text-white font-bold">{p.badges?.AST?.val ?? '-'}</span>
                          <PRTag pr={p.badges?.AST?.pr} />
                        </td>

                        <td className="py-3 px-3 text-right">
                          <span className="text-amber-300 font-bold">{p.badges?.['TS%']?.val ?? '-'}%</span>
                          <PRTag pr={p.badges?.['TS%']?.pr} />
                        </td>

                        <td className="py-3 px-3 text-right">
                          <span className="text-[#FF9100] font-black text-sm">{p.badges?.GmSC?.val ?? '-'}</span>
                          <PRTag pr={p.badges?.GmSC?.pr} />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </section>

      {infoA && (() => {
        const pbpBlockA = resolveStageBlock(pbpLineupDataA, stageA);
        let singleOnOffDiff: number | null = null;
        if (pbpBlockA?.teams) {
          const teamEntry = pbpBlockA.teams[infoA.team_name]?.all?.on_off_players;
          if (Array.isArray(teamEntry)) {
            const found = teamEntry.find(
              (p: any) => String(p.player_name || '').trim() === playerAName.trim()
            );
            if (found && Number.isFinite(Number(found.diff_netrtg))) {
              singleOnOffDiff = Number(found.diff_netrtg);
            }
          }
        }
        const poolLabelMap = PR_POOL_DISPLAY_MAP;
        const activeRadarScores =
          radarMode === 'traditional'
            ? tradRadarA
            : (sitRadarA as Record<string, number> | undefined);
        return (
          <PlayerSingleShareCardModal
            isOpen={showSingleShareModal}
            onClose={() => setShowSingleShareModal(false)}
            radarMode={radarMode}
            currentDims={currentDims}
            radarScores={activeRadarScores}
            poly={polyA}
            player={{
              name: playerAName,
              stage: stageA,
              team: infoA.team_name,
              jersey: infoA.jersey_number,
              position: infoA.position,
              identity: infoA.identity,
              gamesPlayed: Number(infoA.games_played || 0),
              mpg: Number(infoA.mpg || 0),
              ppg: Number(infoA.ppg || 0),
              tsPct: Number(infoA.ts_pct || 0),
              efgPct: Number(infoA.efg_pct || 0),
              usgPct: Number(infoA.usg_pct || 0),
              rpg: Number(infoA.rpg || 0),
              apg: Number(infoA.apg || 0),
              gmsc: Number(infoA.gmsc || 0),
              plusMinus: Number(infoA.plus_minus || 0),
              onOffDiff: singleOnOffDiff,
              q4Ppg: sitPlayerA?.q4_crunch_time?.q4_ppg ?? cardA?.clutch_profile?.q4_stats?.ppg ?? null,
              q4TsPct: sitPlayerA?.q4_crunch_time?.q4_ts_pct ?? cardA?.clutch_profile?.q4_stats?.ts_pct ?? null,
              paintPct: sitPlayerA?.point_composition?.paint_pct ?? null,
              threePct: sitPlayerA?.point_composition?.three_pt_pct ?? null,
              midPct: sitPlayerA?.point_composition?.mid_range_pct ?? null,
              ptsPr: cohortBadgesA.PTS,
              tsPr: cohortBadgesA['TS%'],
              gmscPr: cohortBadgesA.GmSC,
              prPrefix,
              poolLabel: PR_POOL_DISPLAY_MAP[prPoolMode],
              archetypes: archetypesA.map((a) => ({ id: a.id, name: a.name, enName: a.enName })),
            }}
          />
        );
      })()}

      {playerB && infoA && infoB && (() => {
        const getOnOffDiff = (name: string, team: string, stage: string): number | null => {
          const rawPbp = stage === stageA ? pbpLineupDataA : (pbpLineupDataB ?? pbpLineupDataA);
          const pbpBlock = resolveStageBlock(rawPbp, stage);
          if (!pbpBlock?.teams) return null;
          const teamEntry = pbpBlock.teams[team]?.all?.on_off_players;
          if (!Array.isArray(teamEntry)) return null;
          const found = teamEntry.find((p: any) => String(p.player_name || '').trim() === name.trim());
          return found && Number.isFinite(Number(found.diff_netrtg)) ? Number(found.diff_netrtg) : null;
        };
        const poolLabelMap = PR_POOL_DISPLAY_MAP;
        return (
          <PlayerCompareShareCardModal
            isOpen={showCompareShareModal}
            onClose={() => setShowCompareShareModal(false)}
            radarMode={radarMode}
            poolLabel={poolLabelMap[prPoolMode]}
            currentDims={currentDims}
            polyA={polyA}
            polyB={polyB}
            playerA={{
              name: playerAName,
              stage: stageA,
              team: infoA.team_name,
              jersey: infoA.jersey_number,
              position: infoA.position,
              identity: infoA.identity,
              gamesPlayed: Number(infoA.games_played || 0),
              mpg: Number(infoA.mpg || 0),
              ppg: Number(infoA.ppg || 0),
              tsPct: Number(infoA.ts_pct || 0),
              usgPct: Number(infoA.usg_pct || 0),
              onOffDiff: getOnOffDiff(playerAName, infoA.team_name, stageA),
              plusMinus: Number(infoA.plus_minus || 0),
              q4Ppg: sitPlayerA?.q4_crunch_time?.q4_ppg ?? cardA?.clutch_profile?.q4_stats?.ppg ?? null,
              q4TsPct: sitPlayerA?.q4_crunch_time?.q4_ts_pct ?? cardA?.clutch_profile?.q4_stats?.ts_pct ?? null,
              gmsc: Number(infoA.gmsc || 0),
              rpg: Number(infoA.rpg || 0),
              apg: Number(infoA.apg || 0),
            }}
            playerB={{
              name: playerBName,
              stage: stageB,
              team: infoB.team_name,
              jersey: infoB.jersey_number,
              position: infoB.position,
              identity: infoB.identity,
              gamesPlayed: Number(infoB.games_played || 0),
              mpg: Number(infoB.mpg || 0),
              ppg: Number(infoB.ppg || 0),
              tsPct: Number(infoB.ts_pct || 0),
              usgPct: Number(infoB.usg_pct || 0),
              onOffDiff: getOnOffDiff(playerBName, infoB.team_name, stageB),
              plusMinus: Number(infoB.plus_minus || 0),
              q4Ppg: sitPlayerB?.q4_crunch_time?.q4_ppg ?? cardB?.clutch_profile?.q4_stats?.ppg ?? null,
              q4TsPct: sitPlayerB?.q4_crunch_time?.q4_ts_pct ?? cardB?.clutch_profile?.q4_stats?.ts_pct ?? null,
              gmsc: Number(infoB.gmsc || 0),
              rpg: Number(infoB.rpg || 0),
              apg: Number(infoB.apg || 0),
            }}
          />
        );
      })()}
    </div>
  );
}

export default function PlayerCardsPage() {
  return (
    <Suspense fallback={<div className="p-16 text-center text-gray-500">正在加載球員戰力卡...</div>}>
      <PlayerCardsContent />
    </Suspense>
  );
}