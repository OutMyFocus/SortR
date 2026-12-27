// The name of the picture Scryfall keeps for a set's symbol.
//
// Most sets keep it under their own code, and a token (TFRC), substitute card (SMID) or promo
// (PCLB) set under its main set's. The sets below use another symbol: Secret Lair a star, an
// oversized set its main set's, the old duel decks their own numbering. Asking for a name that
// doesn't exist is a failed download on every visit and a blank where the symbol goes.
// Made from Scryfall's list of sets (api.scryfall.com/sets, each set's icon_svg_uri) on
// 2026-12-27. A set newer than that is simply tried under its own code, as before.
(() => {
  // symbol: the sets that use it
  const OTHER = {
    "star": "cp1 cp2 cp3 dbl f11 f12 f13 f14 f15 f16 f17 f18 g17 gdy hho j12 j13 j14 j15 j16 j17 j18 j19 lmar o90p olep " +
          "p30a p30h p30m p30t pcbb pcel pewk pf19 pf20 pf23 pf24 pf25 pf26 pf27 pgpx ph17 ph18 ph19 ph20 ph21 ph22 ph23 " +
          "phtr pjsc pl21 pl22 pl23 pl24 pl25 pl26 plg20 plg21 plg22 plg24 plg25 plny pltc pmda pnat ppp1 ppro pr23 prcq " +
          "ps18 pspl pss2 pss3 pss4 pss5 psvc purl pw11 pw12 pw21 pw22 pw23 pw24 pw25 pw26 pw27 pwcs q06 q07 sch slc sld " +
          "slp slu slx wdmu wmc wmkm wwoe",
    "dci": "f01 f02 f03 f04 f05 f06 f07 f08 f09 f10 g00 g01 g02 g03 g04 g05 g06 g07 g08 g09 g10 g11 mpr p03 p04 p05 p06 " +
         "p2hg phop pjas pjjt pjse pr2 psus",
    "planeswalker": "cmb1 cmb2 ounk plst punk ulst unk",
    "parl": "pal02 pal03 pal04 pal05 pal06 parl",
    "pmps": "pmps07 pmps08 pmps09 pmps10 pmps11",
    "archie": "j20 p22 p23 pj21",
    "bro": "abro fbro mbro ptbro",
    "dmu": "admu fdmu mdmu ptdmu",
    "one": "aone fone mone wone",
    "afr": "aafr mafr oafr",
    "clb": "aclb mclb oclb",
    "fin": "afin rfin wfin",
    "grn": "gk1 prwk tgk1",
    "ltr": "altr fltr mltr",
    "mh2": "amh2 h2r mmh2",
    "mom": "amom fmom wmom",
    "pmei": "olgc ovnt pmei",
    "rna": "gk2 prw2 tgk2",
    "snc": "asnc msnc ptsnc",
    "tla": "atla ftla jtla",
    "acr": "aacr macr",
    "bng": "tbth thp2",
    "dd1": "evg tevg",
    "dd2": "jvc tjvc",
    "ddc": "dvd tdvd",
    "ddd": "gvl tgvl",
    "fdn": "afdn ffdn",
    "jou": "tdag thp3",
    "khm": "akhm mkhm",
    "m15": "pdp15 ppc1",
    "mh1": "amh1 h1r",
    "mid": "amid mmid",
    "neo": "aneo mneo",
    "parl2": "pal00 pal01",
    "phuk": "phuk psal",
    "pmtg2": "pdp12 pmps06",
    "stx": "astx mstx",
    "ths": "tfth thp1",
    "vow": "avow mvow",
    "znr": "aznr mznr",
    "3ed": "fbb",
    "4ed": "4bb",
    "afc": "oafc",
    "arc": "oarc",
    "avr": "phel",
    "bfz": "pss1",
    "blb": "ablb",
    "c13": "oc13",
    "c14": "oc14",
    "c15": "oc15",
    "c16": "oc16",
    "c17": "oc17",
    "c18": "oc18",
    "c19": "oc19",
    "c20": "oc20",
    "c21": "oc21",
    "chr": "bchr",
    "clu": "fclu",
    "cm1": "ocm1",
    "cmd": "ocmd",
    "cmm": "acmm",
    "csp": "cst",
    "dft": "adft",
    "dpa": "pdp10",
    "dsk": "adsk",
    "dtk": "ptkdf",
    "e01": "oe01",
    "ecl": "aecl",
    "eoe": "aeoe",
    "fic": "afic",
    "fra": "afra",
    "frf": "ugin",
    "hob": "ahob",
    "hoc": "ahoc",
    "hop": "ohop",
    "inr": "ainr",
    "j22": "fj22",
    "j25": "fj25",
    "jmp": "fjmp",
    "lci": "alci",
    "ltc": "altc",
    "m13": "pdp13",
    "m14": "pdp14",
    "m19": "g18",
    "mh3": "amh3",
    "mic": "omic",
    "mkm": "amkm",
    "msc": "fmsc",
    "msh": "amsh",
    "ori": "ps15",
    "otj": "aotj",
    "papac": "palp",
    "past": "pmic",
    "pbook": "phpr",
    "pc2": "opc2",
    "pca": "opca",
    "pdrc": "pdrc",
    "peuro": "pelp",
    "pgru": "pgru",
    "pidw": "pidw",
    "psal": "ps11",
    "psum": "sum",
    "pxbox": "pdtp",
    "rav": "pmps",
    "sos": "asos",
    "spm": "aspm",
    "tdm": "atdm",
    "tle": "atle",
    "tmc": "ftmc",
    "tmt": "atmt",
    "trc": "atrc",
    "trk": "atrk",
    "tsp": "tsb",
    "usg": "pal99",
    "vis": "mgb",
    "voc": "ovoc",
    "war": "ps19",
    "woe": "awoe",
    "x2ps": "itp",
    "xln": "pxtc"
  };
  // Sets Scryfall only has its blank stand-in for: no symbol is asked for.
  const NONE = "fnm g99 jgp jp1 l12 l13 l14 l15 l16 l17 p07 p08 p09 p10 p11 p15a pcmp plgm pred ps14 ps16 ps17 psdc pssc ptc " +
               "pwor pwos rqs wc00 wc01 wc02 wc03 wc04 wc97 wc98 wc99";
  const named = new Map();
  for (const [symbol, codes] of Object.entries(OTHER)) for (const code of codes.split(" ")) named.set(code, symbol);
  for (const code of NONE.split(" ")) named.set(code, "");

  // The symbol's name for a set code ("" when there is none to ask for).
  function name(code) {
    const c = String(code == null ? "" : code).toLowerCase();
    if (!/^[a-z0-9]{2,6}$/.test(c)) return "";
    if (named.has(c)) return named.get(c);
    return /^[tsp][a-z0-9]{3}$/.test(c) ? c.slice(1) : c;
  }
  // For a style attribute: the symbol as --sym, drawn in the text color by the page's CSS.
  const style = code => { const n = name(code); return n ? `--sym: url('https://svgs.scryfall.io/sets/${n}.svg')` : ""; };
  window.SETSYM = { name, style };
})();
