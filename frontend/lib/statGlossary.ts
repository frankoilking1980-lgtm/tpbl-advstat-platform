export interface StatGlossaryEntry {
  key: string;
  label: string;
  plainText: string;
}

export const STAT_GLOSSARY: Record<string, StatGlossaryEntry> = {
  'eFG%': {
    key: 'eFG%',
    label: '有效命中率',
    plainText: '加計三分球 1.5 倍權重的投籃命中率，真實反映外線火力。',
  },
  'TS%': {
    key: 'TS%',
    label: '真實命中率',
    plainText: '綜合兩分、三分與罰球的高效指標，衡量每波出手得分效率。',
  },
  '3PAr': {
    key: '3PAr',
    label: '三分出手佔比',
    plainText: '每 100 次出手中有多少是三分球，看出球隊或球員打法傾向。',
  },
  FTr: {
    key: 'FTr',
    label: '買犯率',
    plainText: '越高代表越擅長切入或對抗製造罰球殺傷力。',
  },
  'USG%': {
    key: 'USG%',
    label: '球權使用率',
    plainText: '球員在場時佔全隊終結進攻的比例，衡量進攻核心程度。',
  },
  'AST%': {
    key: 'AST%',
    label: '助攻率',
    plainText: '球員在場時隊友進球中有多少比例由他助攻，反映串聯能力。',
  },
  'TOV%': {
    key: 'TOV%',
    label: '失誤率',
    plainText: '每 100 次進攻發生的失誤比例，越低代表控球與保護球權越穩。',
  },
  'ORB%': {
    key: 'ORB%',
    label: '進攻籃板率',
    plainText: '己方投丟後搶下進攻籃板的比例，代表爭取二次進攻的能力。',
  },
  'DRB%': {
    key: 'DRB%',
    label: '防守籃板率',
    plainText: '對手投丟後成功抓下防守籃板的比例，保護籃板不給二次機會。',
  },
  PACE: {
    key: 'PACE',
    label: '比賽節奏',
    plainText: '換算成 48 分鐘的雙方攻防回合數，越高代表球風越快。',
  },
  ORTG: {
    key: 'ORTG',
    label: '進攻效率',
    plainText: '每 100 個進攻回合能拿幾分，排除節奏快慢後最準確的火力指標。',
  },
  DRTG: {
    key: 'DRTG',
    label: '防守效率',
    plainText: '每 100 個防守回合會失幾分，數值越低代表防守壓迫越強。',
  },
  NetRtg: {
    key: 'NetRtg',
    label: '淨效率值',
    plainText: '進攻效率減去防守效率，正值越高代表該陣容或球隊越能贏分。',
  },
  WOWY: {
    key: 'WOWY',
    label: '同場／缺陣影響',
    plainText: '比較球員在場與不在場時，球隊淨效率值的真實勝負落差。',
  },
  GmSc: {
    key: 'GmSc',
    label: '單場表現值',
    plainText: '綜合得分、籃板、助攻、抄截與失誤打鐵的單場貢獻總評分。',
  },
};

const STAT_ALIAS_MAP: Record<string, string> = {
  efg: 'eFG%',
  'efg%': 'eFG%',
  ts: 'TS%',
  'ts%': 'TS%',
  '3par': '3PAr',
  '3par%': '3PAr',
  threepar: '3PAr',
  ftr: 'FTr',
  'ftr%': 'FTr',
  usg: 'USG%',
  'usg%': 'USG%',
  ast: 'AST%',
  'ast%': 'AST%',
  tov: 'TOV%',
  'tov%': 'TOV%',
  orb: 'ORB%',
  'orb%': 'ORB%',
  drb: 'DRB%',
  'drb%': 'DRB%',
  pace: 'PACE',
  ortg: 'ORTG',
  on_ortg: 'ORTG',
  'on ortg': 'ORTG',
  'lineup ortg': 'ORTG',
  drtg: 'DRTG',
  on_drtg: 'DRTG',
  'on drtg': 'DRTG',
  'lineup drtg': 'DRTG',
  netrtg: 'NetRtg',
  'net rtg': 'NetRtg',
  on_netrtg: 'NetRtg',
  off_netrtg: 'NetRtg',
  diff_netrtg: 'NetRtg',
  'netrtg 淨效率': 'NetRtg',
  wowy: 'WOWY',
  diff: 'WOWY',
  gmsc: 'GmSc',
};

export function getStatGlossaryEntry(statKey: string): StatGlossaryEntry | null {
  const cleaned = statKey.trim();
  if (!cleaned) return null;
  if (STAT_GLOSSARY[cleaned]) return STAT_GLOSSARY[cleaned];
  const mappedKey = STAT_ALIAS_MAP[cleaned.toLowerCase()];
  if (mappedKey && STAT_GLOSSARY[mappedKey]) {
    return STAT_GLOSSARY[mappedKey];
  }
  return null;
}
