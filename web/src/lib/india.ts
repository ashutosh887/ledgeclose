/** GST state codes laid out as a tile cartogram: one tile per state or UT, placed by rough
 *  geographic position (column west to east, row north to south). */
export type Tile = { code: string; abbr: string; name: string; col: number; row: number }

export const INDIA_TILES: Tile[] = [
  { code: "01", abbr: "JK", name: "Jammu and Kashmir", col: 2, row: 0 },
  { code: "38", abbr: "LA", name: "Ladakh", col: 3, row: 0 },
  { code: "04", abbr: "CH", name: "Chandigarh", col: 1, row: 1 },
  { code: "03", abbr: "PB", name: "Punjab", col: 2, row: 1 },
  { code: "02", abbr: "HP", name: "Himachal Pradesh", col: 3, row: 1 },
  { code: "06", abbr: "HR", name: "Haryana", col: 2, row: 2 },
  { code: "05", abbr: "UK", name: "Uttarakhand", col: 3, row: 2 },
  { code: "12", abbr: "AR", name: "Arunachal Pradesh", col: 7, row: 2 },
  { code: "08", abbr: "RJ", name: "Rajasthan", col: 1, row: 3 },
  { code: "07", abbr: "DL", name: "Delhi", col: 2, row: 3 },
  { code: "09", abbr: "UP", name: "Uttar Pradesh", col: 3, row: 3 },
  { code: "10", abbr: "BR", name: "Bihar", col: 4, row: 3 },
  { code: "11", abbr: "SK", name: "Sikkim", col: 5, row: 3 },
  { code: "18", abbr: "AS", name: "Assam", col: 6, row: 3 },
  { code: "13", abbr: "NL", name: "Nagaland", col: 7, row: 3 },
  { code: "24", abbr: "GJ", name: "Gujarat", col: 0, row: 4 },
  { code: "23", abbr: "MP", name: "Madhya Pradesh", col: 2, row: 4 },
  { code: "22", abbr: "CG", name: "Chhattisgarh", col: 3, row: 4 },
  { code: "20", abbr: "JH", name: "Jharkhand", col: 4, row: 4 },
  { code: "19", abbr: "WB", name: "West Bengal", col: 5, row: 4 },
  { code: "17", abbr: "ML", name: "Meghalaya", col: 6, row: 4 },
  { code: "14", abbr: "MN", name: "Manipur", col: 7, row: 4 },
  { code: "26", abbr: "DH", name: "Dadra and Nagar Haveli and Daman and Diu", col: 0, row: 5 },
  { code: "27", abbr: "MH", name: "Maharashtra", col: 1, row: 5 },
  { code: "36", abbr: "TS", name: "Telangana", col: 2, row: 5 },
  { code: "21", abbr: "OD", name: "Odisha", col: 4, row: 5 },
  { code: "16", abbr: "TR", name: "Tripura", col: 6, row: 5 },
  { code: "15", abbr: "MZ", name: "Mizoram", col: 7, row: 5 },
  { code: "30", abbr: "GA", name: "Goa", col: 1, row: 6 },
  { code: "29", abbr: "KA", name: "Karnataka", col: 2, row: 6 },
  { code: "37", abbr: "AP", name: "Andhra Pradesh", col: 3, row: 6 },
  { code: "32", abbr: "KL", name: "Kerala", col: 2, row: 7 },
  { code: "33", abbr: "TN", name: "Tamil Nadu", col: 3, row: 7 },
  { code: "34", abbr: "PY", name: "Puducherry", col: 4, row: 7 },
  { code: "35", abbr: "AN", name: "Andaman and Nicobar Islands", col: 6, row: 7 },
  { code: "31", abbr: "LD", name: "Lakshadweep", col: 1, row: 8 },
]

export const STATE_NAME: Record<string, string> = Object.fromEntries(INDIA_TILES.map((t) => [t.code, t.name]))
