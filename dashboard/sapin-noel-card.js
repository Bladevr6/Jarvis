/*
 * sapin-noel-card — carte Lovelace « Sapin de Noël » pour Home Assistant
 * =====================================================================
 * Un sapin lumineux miniature, dessiné en SVG et animé LED par LED, dans une seule carte :
 * marche/arrêt, choix d'ambiance, luminosité, et une vue détaillée (toucher le sapin).
 *
 * Installation : copier ce fichier dans /config/www/, puis Paramètres > Tableaux de bord > ⋮ > Ressources :
 *   /local/sapin-noel-card.js   (type « Module JavaScript »)
 * Carte :   type: custom:sapin-noel-card
 *           entity: light.h6840
 *
 * RÈGLE D'HONNÊTETÉ. Le dessin à l'écran n'est PAS une copie du vrai sapin : Home Assistant ne sait pas
 * piloter ses LED une à une. La carte lit ce que l'entité accepte réellement (marche/arrêt, luminosité,
 * couleur, scènes du fabricant) et n'envoie que cela. Une ligne « vrai sapin » dit toujours ce que le
 * sapin du jardin fait vraiment ; tout le reste est marqué « à l'écran ».
 *
 * Fichier unique, sans dépendance ni compilation. Plan :
 *   1. Outils            2. Palettes           3. Ambiances (table de référence)
 *   4. Vrai sapin : capacités et commandes     5. Dessin SVG et animation des LED
 *   6. Apparence (CSS)   7. La carte           8. Enregistrement
 */

/* ------------------------------------------------------------------------------------------------ 1. Outils */

const TOUR = Math.PI * 2;
const frac = (x) => x - Math.floor(x);
const borner = (x, min, max) => (x < min ? min : x > max ? max : x);
const lisser = (x) => { const v = borner(x, 0, 1); return v * v * (3 - 2 * v); };

// Hasard reproductible (0..1) : la même LED au même instant donne toujours le même tirage.
function alea(a, b) {
  let n = Math.imul(a + 1, 374761393) ^ Math.imul(b + 1, 668265263);
  n = Math.imul(n ^ (n >>> 13), 1274126177);
  return ((n ^ (n >>> 16)) >>> 0) / 4294967296;
}

// Couleur d'une palette parcourue en boucle (x : 0..1), avec fondu d'une couleur à la suivante.
function degrade(palette, x, out) {
  const n = palette.length, p = frac(x) * n, i = Math.floor(p), f = p - i;
  const a = palette[i % n], b = palette[(i + 1) % n];
  out[0] = a[0] + (b[0] - a[0]) * f;
  out[1] = a[1] + (b[1] - a[1]) * f;
  out[2] = a[2] + (b[2] - a[2]) * f;
}

function teinter(out, couleur, force) {
  out[0] = couleur[0] * force;
  out[1] = couleur[1] * force;
  out[2] = couleur[2] * force;
}

// « Noël traditionnel » -> « noel_traditionnel » : sert à reconnaître une ambiance ou une scène par son nom.
const normaliser = (texte) => String(texte == null ? '' : texte).toLowerCase().normalize('NFD')
  .replace(/[̀-ͯ]/g, '').replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '');

const echapper = (texte) => String(texte).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

/* ---------------------------------------------------------------------------------------------- 2. Palettes */

// « unie » : nom de la première couleur. C'est elle que reçoit le vrai sapin quand une ambiance ne peut
// lui envoyer qu'une couleur pour tout le sapin. « kelvin » : palette blanche, envoyée en température de blanc.
const PALETTES = {
  arc_en_ciel: { nom: 'Arc-en-ciel', unie: 'rouge', couleurs: [[255, 45, 45], [255, 150, 0], [255, 230, 0], [50, 220, 90], [0, 170, 255], [150, 80, 255]] },
  balle: { nom: 'Balle rebondissante', unie: 'bleu', couleurs: [[40, 120, 255], [0, 200, 255], [255, 80, 170], [255, 150, 40], [90, 255, 190]] },
  noel: { nom: 'Noël', unie: 'vert', couleurs: [[30, 200, 70], [255, 35, 30], [255, 244, 225]] },
  aurore: { nom: 'Aurore', unie: 'vert émeraude', couleurs: [[40, 225, 140], [30, 200, 220], [140, 90, 255]] },
  glace: { nom: 'Glace', unie: 'bleu glacier', couleurs: [[70, 160, 255], [200, 235, 255], [40, 90, 255]] },
  crepuscule: { nom: 'Crépuscule', unie: 'rose', couleurs: [[255, 70, 160], [150, 80, 255], [40, 160, 255]] },
  feu: { nom: 'Feu', unie: 'rouge orangé', couleurs: [[255, 60, 20], [255, 140, 0], [255, 220, 80]] },
  blanc_chaud: { nom: 'Blanc chaud', unie: 'blanc chaud', kelvin: 2700, couleurs: [[255, 186, 110], [255, 214, 160]] },
  blanc_froid: { nom: 'Blanc froid', unie: 'blanc froid', kelvin: 6500, couleurs: [[225, 238, 255], [170, 205, 255]] },
  bonbon: { nom: 'Multicolore', unie: 'rose vif', couleurs: [[255, 50, 90], [255, 200, 0], [60, 220, 100], [40, 170, 255], [200, 90, 255], [255, 120, 40]] },
};

/* --------------------------------------------------------------------------------------------- 3. Ambiances */

/*
 * TABLE DE RÉFÉRENCE DES AMBIANCES. Tout part d'ici : le menu, la vue détaillée, l'animation, les commandes.
 *   nom, detail : textes affichés.
 *   palette     : palette par défaut (la vue détaillée permet d'en choisir une autre).
 *   animer(led, t, palette, out) : couleur d'UNE LED à l'instant t, écrite dans out = [r, v, b] (0..255).
 *       led = { i, tige, rang, pos (0 en haut .. 1 en bas), tour (0..1 autour du cône), g1, g2 (hasards fixes) }
 *       t   = temps d'animation en secondes, déjà multiplié par la vitesse choisie ; la luminosité est
 *             appliquée ensuite par le moteur. Tout ceci n'existe QU'À L'ÉCRAN.
 *   reel        : ce que le VRAI sapin reçoit, si l'entité en est capable :
 *       { type: 'scene', scene: 'rainbow' }  une scène du fabricant, par son nom dans Home Assistant ;
 *       { type: 'couleur' }                  une seule couleur pour tout le sapin (la première de la palette) ;
 *       { type: 'rien' }                     rien : l'ambiance n'existe qu'à l'écran.
 *     (La clé « commandes » de la carte peut remplacer ce choix, y compris par un script.)
 *   phrase      : ce que fait alors le vrai sapin, dit à l'utilisateur ({couleur} = nom de la couleur envoyée).
 */
const PHRASE_COULEUR = 'Le vrai sapin affiche seulement un {couleur} uni (approximation).';
const PHRASE_ECRAN = 'À l’écran seulement : le vrai sapin garde son réglage.';

// Les balles de « Balle rebondissante » : [couleur dans la palette, rayon (part de la hauteur du sapin), rebonds par seconde, décalage].
// Réglées d'après une vidéo du vrai sapin : le bleu domine (deux balles), puis une cyan, une rose et une petite orange.
const BALLES = [[0, 0.24, 0.36, 0], [1, 0.16, 0.44, 0.37], [2, 0.12, 0.52, 0.71], [3, 0.08, 0.61, 0.19], [0, 0.17, 0.4, 0.55]];

const AMBIANCES = [
  {
    id: 'arc_en_ciel', nom: 'Arc-en-ciel', detail: 'Arc-en-ciel animé', palette: 'arc_en_ciel',
    reel: { type: 'scene', scene: 'rainbow' },
    phrase: 'Effet « Arc-en-ciel » envoyé au vrai sapin ; son dessin peut différer de l’écran.',
    animer(led, t, palette, out) {            // bandes de couleur qui descendent en spirale
      degrade(palette, led.pos * 0.85 + led.tour * 0.4 - t * 0.11, out);
      teinter(out, out, 0.84 + 0.16 * Math.sin(t * 2.3 + led.g1 * TOUR));
    },
  },
  {
    id: 'balle', nom: 'Balle rebondissante', detail: 'Grosses balles de lumière qui rebondissent', palette: 'balle',
    reel: { type: 'couleur' }, phrase: PHRASE_COULEUR,
    animer(led, t, palette, out) {            // d'après le vrai sapin filmé : étoile rose, sapin sombre, grosses balles de points lumineux
      const n = palette.length;
      if (led.etoile) { teinter(out, palette[2 % n], 0.85 + 0.15 * Math.sin(t * 2 + led.g1 * TOUR)); return; }
      teinter(out, palette[0], 0.2 + 0.05 * Math.sin(t * 1.3 + led.g1 * TOUR));   // hors des balles, le sapin est presque éteint
      let eclat = 0, couleur = null;
      for (let b = 0; b < BALLES.length; b++) {
        const balle = BALLES[b], rayon = balle[1], sol = 1 - rayon * 0.5;          // au sol, la balle s'écrase à moitié
        const cours = t * balle[2] + balle[3] + 0.05 * Math.sin(led.tour * TOUR + b * 2);   // léger retard d'une tige à l'autre : la balle penche
        const rebond = Math.floor(cours), p = cours - rebond;
        const hauteur = 0.5 + 0.5 * alea(b, 23 + rebond);                          // chaque rebond monte à sa propre hauteur
        const ecart = Math.abs(led.pos - (sol - hauteur * (sol - 0.1) * (1 - (2 * p - 1) ** 2)));   // pos : 1 à la base, 0 au sommet
        const e = ecart < rayon ? 1 - (ecart / rayon) ** 2 : 0;
        if (e > eclat) { eclat = e; couleur = palette[balle[0] % n]; }
      }
      if (couleur) {     // dans la balle : points qui scintillent, quelques-uns presque blancs
        const blanc = led.g2 > 0.85 ? 0.6 : 0.12, force = eclat * (0.8 + 0.2 * Math.sin(t * 5 + led.g1 * TOUR));
        out[0] += (couleur[0] + (255 - couleur[0]) * blanc - out[0]) * force;
        out[1] += (couleur[1] + (255 - couleur[1]) * blanc - out[1]) * force;
        out[2] += (couleur[2] + (255 - couleur[2]) * blanc - out[2]) * force;
      }
    },
  },
  {
    id: 'noel', nom: 'Noël traditionnel', detail: 'Rouge, vert et blanc', palette: 'noel',
    reel: { type: 'couleur' }, phrase: PHRASE_COULEUR,
    animer(led, t, palette, out) {            // guirlande : les couleurs alternent et glissent lentement
      const n = palette.length, x = led.rang * 0.5 + led.tige * 0.34 + t * 0.3, i = Math.floor(x);
      const m = lisser((x - i - 0.65) / 0.35), a = palette[((i % n) + n) % n], b = palette[(((i + 1) % n) + n) % n];   // i peut être négatif (étoile)
      const force = 0.8 + 0.2 * Math.sin(t * 2.6 + led.g1 * TOUR);
      out[0] = (a[0] + (b[0] - a[0]) * m) * force;
      out[1] = (a[1] + (b[1] - a[1]) * m) * force;
      out[2] = (a[2] + (b[2] - a[2]) * m) * force;
    },
  },
  {
    id: 'aurore', nom: 'Aurore boréale', detail: 'Voiles verts et violets', palette: 'aurore',
    reel: { type: 'couleur' }, phrase: PHRASE_COULEUR,
    animer(led, t, palette, out) {            // voiles lents qui ondulent autour du cône
      const a = led.tour * TOUR, p = led.pos;
      const onde = 0.5 * Math.sin(a * 2 + t * 0.35 + 1.4 * Math.sin(p * 3.1 + t * 0.23)) + 0.5 * Math.sin(a - t * 0.21 + p * 5.2);
      degrade(palette, 0.5 + 0.35 * onde + p * 0.2, out);
      const voile = 0.5 + 0.5 * Math.sin(a * 3 - t * 0.5 + p * 2 + onde);
      teinter(out, out, 0.2 + 0.8 * voile * voile);
    },
  },
  {
    id: 'cascade', nom: 'Cascade', detail: 'Gouttes de lumière qui descendent', palette: 'glace',
    reel: { type: 'couleur' }, phrase: PHRASE_COULEUR,
    animer(led, t, palette, out) {            // deux gouttes par tige : tête claire, traîne qui s'efface vers le haut
      const vitesse = 0.3 + 0.14 * alea(led.tige, 7);
      const d = frac((t * vitesse + alea(led.tige, 3) - led.pos) * 2) / 2;
      const traine = d < 0.3 ? (1 - d / 0.3) ** 2.2 : 0;
      degrade(palette, led.tige / 12 + t * 0.02, out);
      teinter(out, out, 0.07 + 0.93 * traine);
      if (d < 0.025) { out[0] += 150; out[1] += 150; out[2] += 150; }
    },
  },
  {
    id: 'vague', nom: 'Vague tournante', detail: 'Vague lumineuse qui tourne', palette: 'crepuscule',
    reel: { type: 'couleur' }, phrase: PHRASE_COULEUR,
    animer(led, t, palette, out) {            // deux bras de lumière en spirale qui tournent autour du cône
      const phase = led.tour - t * 0.2 + led.pos * 0.55;
      const bras = (0.5 + 0.5 * Math.cos(phase * 2 * TOUR)) ** 3;
      degrade(palette, phase * 0.5 + t * 0.03, out);
      teinter(out, out, 0.09 + 0.91 * bras);
    },
  },
  {
    id: 'blanc_chaud', nom: 'Blanc chaud', detail: 'Blanc chaud scintillant', palette: 'blanc_chaud',
    reel: { type: 'couleur' }, phrase: PHRASE_COULEUR,
    animer(led, t, palette, out) {            // fond calme ; chaque LED s'éteint presque, puis lance un éclat
      const p = frac(t / (2.4 + 4 * led.g1) + led.g2 * 13);
      let force = 0.6 + 0.12 * Math.sin(t * 0.9 + led.g1 * TOUR);
      if (p < 0.09) force += (1 - p / 0.09) * 0.55;
      else if (p > 0.9) force *= 1 - 0.75 * (p - 0.9) / 0.1;
      degrade(palette, led.g2 * 0.5, out);
      teinter(out, out, force);
    },
  },
  {
    id: 'neige', nom: 'Neige', detail: 'Flocons blancs qui tombent', palette: 'blanc_froid',
    reel: { type: 'couleur' }, phrase: PHRASE_COULEUR,
    animer(led, t, palette, out) {            // flocons clairsemés, chacun à sa vitesse, sur un fond à peine éclairé
      const vitesse = 0.07 + 0.16 * alea(led.tige, 11);
      const d = frac((t * vitesse + alea(led.tige, 5)) * 3 - led.pos * 3) / 3;
      const flocon = d < 0.035 ? 1 - d / 0.035 : 0;
      const fond = 0.1 + 0.06 * Math.sin(t * 1.3 + led.g1 * 40);
      degrade(palette, led.g2 * 0.5, out);
      teinter(out, out, Math.min(1, fond + flocon));
    },
  },
  {
    id: 'multicolore', nom: 'Multicolore', detail: 'Couleurs au hasard', palette: 'bonbon',
    reel: { type: 'rien' }, phrase: PHRASE_ECRAN,
    animer(led, t, palette, out) {            // chaque LED tire une nouvelle couleur à son rythme, en fondu
      const n = palette.length, x = t / (1.6 + 2.6 * led.g1) + led.g2 * 20, i = Math.floor(x);
      const m = lisser((x - i - 0.7) / 0.3);
      const a = palette[Math.floor(alea(led.i, i) * n)], b = palette[Math.floor(alea(led.i, i + 1) * n)];
      out[0] = (a[0] + (b[0] - a[0]) * m) * 0.9;
      out[1] = (a[1] + (b[1] - a[1]) * m) * 0.9;
      out[2] = (a[2] + (b[2] - a[2]) * m) * 0.9;
    },
  },
  {
    id: 'respiration', nom: 'Respiration', detail: 'Le sapin respire doucement', palette: 'aurore',
    reel: { type: 'couleur' }, phrase: PHRASE_COULEUR,
    animer(led, t, palette, out) {            // tout le sapin s'éclaire et s'assombrit, du haut vers le bas
      const souffle = 0.5 - 0.5 * Math.cos((t * 0.22 - led.pos * 0.12) * TOUR);
      degrade(palette, t * 0.03 + led.pos * 0.06, out);
      teinter(out, out, 0.1 + 0.9 * souffle ** 1.6);
    },
  },
];

// Noms affichés des scènes du fabricant (Govee H6840) ; une scène inconnue garde son nom d'origine.
const NOMS_SCENES = {
  rainbow: 'Arc-en-ciel', meteor: 'Météore', star: 'Étoile', bubble: 'Bulles', valentines_day: 'Saint-Valentin', stack: 'Empilement',
  lottery_machine: 'Loterie', countdown: 'Compte à rebours', ring_toss: 'Lancer d’anneaux', dodging: 'Esquive', poker: 'Poker',
  aircraft_battle: 'Bataille d’avions',
};
const nomScene = (scene) => NOMS_SCENES[normaliser(scene)] || String(scene).replace(/_/g, ' ');

// Scène du fabricant sans équivalent dans la table : le vrai sapin la joue, l'écran ne prétend pas l'imiter.
function ambianceDeScene(scene) {
  return {
    id: 'scene:' + scene, nom: 'Scène « ' + nomScene(scene) + ' »', detail: 'Scène intégrée au sapin', palette: 'blanc_froid',
    reel: { type: 'scene', scene },
    phrase: 'Scène « ' + nomScene(scene) + ' » envoyée au vrai sapin. L’écran ne l’imite pas : simple scintillement.',
    animer(led, t, palette, out) {
      teinter(out, palette[1], 0.42 + 0.24 * Math.sin(t * 0.8 + led.g1 * TOUR));
    },
  };
}

// Le vrai sapin a été réglé ailleurs (autre carte, voix, application Govee) : l'écran montre la couleur que
// Home Assistant relit sur lui. Un effet lancé depuis l'application Govee (DIY, scène) reste invisible pour
// Home Assistant : la phrase le dit. Cette ambiance n'est pas proposée dans les menus : la carte y passe d'elle-même.
const AMBIANCE_UNIE = {
  id: 'unie', nom: 'Couleur actuelle', detail: 'La couleur que Home Assistant relit sur le vrai sapin', palette: 'blanc_chaud', reel: { type: 'actuel' },
  animer(led, t, palette, out) {
    teinter(out, palette[0], 0.8 + 0.2 * Math.sin(t * 1.1 + led.g1 * TOUR));
  },
};

const trouverAmbiance = (id) => AMBIANCES.find((a) => a.id === id) || (id === AMBIANCE_UNIE.id ? AMBIANCE_UNIE : null)
  || (String(id).startsWith('scene:') ? ambianceDeScene(String(id).slice(6)) : null);

// Retrouve une ambiance à partir d'un texte libre (état d'un helper, option d'un input_select).
function ambianceDepuisTexte(texte) {
  const t = normaliser(texte);
  if (!t) return null;
  const colle = (cle) => t === cle || t.startsWith(cle + '_') || t.endsWith('_' + cle) || t.includes('_' + cle + '_');
  return AMBIANCES.find((a) => t === a.id || t === normaliser(a.nom))
    || AMBIANCES.find((a) => colle(a.id) || colle(normaliser(a.nom))) || null;
}

/* ------------------------------------------------------------------- 4. Vrai sapin : capacités et commandes */

// Ce que l'entité accepte VRAIMENT, d'après Home Assistant. Rien n'est supposé d'après le modèle.
function lireCapacites(entite) {
  const attributs = entite ? entite.attributes : {};
  const modes = attributs.supported_color_modes || [];
  const aDesEffets = (attributs.supported_features & 4) && Array.isArray(attributs.effect_list);
  return {
    existe: !!entite,
    joignable: !!entite && entite.state !== 'unavailable',
    allume: !!entite && entite.state === 'on',
    luminosite: modes.some((m) => m !== 'onoff'),
    couleur: modes.some((m) => ['hs', 'xy', 'rgb', 'rgbw', 'rgbww'].includes(m)),
    blanc: modes.includes('color_temp'),
    effets: aDesEffets ? attributs.effect_list.filter((e) => normaliser(e) !== 'none') : [],
    kelvinMin: attributs.min_color_temp_kelvin || 2000,
    kelvinMax: attributs.max_color_temp_kelvin || 6500,
  };
}

const effetEnCours = (entite) => {
  const effet = entite && entite.attributes.effect;
  return effet && normaliser(effet) !== 'none' ? effet : null;
};

// La couleur que Home Assistant relit sur le vrai sapin (un blanc réglable est rendu par une teinte approchée) ;
// null s'il ne relit aucune couleur (noir, ou rien).
function couleurRelue(entite) {
  const a = entite ? entite.attributes : {};
  if (a.color_mode === 'color_temp' && a.color_temp_kelvin) {
    const froid = lisser((a.color_temp_kelvin - 2700) / 3800), chaud = PALETTES.blanc_chaud.couleurs[0], bleu = PALETTES.blanc_froid.couleurs[0];
    return chaud.map((v, i) => Math.round(v + (bleu[i] - v) * froid));
  }
  const rgb = a.rgb_color;
  return Array.isArray(rgb) && rgb[0] + rgb[1] + rgb[2] > 30 ? rgb : null;
}
const couleurReelle = (entite) => couleurRelue(entite) || PALETTES.blanc_chaud.couleurs[1];   // à défaut : teinte neutre à l'écran

const texteErreur = (erreur) => (erreur && (erreur.message || (erreur.error && erreur.error.message))) || 'liaison avec Home Assistant perdue';

/*
 * Décide, pour une ambiance, CE QUI PART VERS LE VRAI SAPIN et LA PHRASE qui le dit. Les deux sortent de la
 * même fonction : la carte ne peut donc pas afficher autre chose que ce qu'elle envoie.
 * Résultat : { type: 'scene' | 'couleur' | 'blanc' | 'script' | 'rien' | 'ecran', donnees?, script?, phrase, court }
 *   « ecran » = l'entité ne sait pas faire ce que l'ambiance demandait ; « court » = résumé pour les listes.
 */
function resoudreReel(ambiance, palette, cap, surcharge) {
  const reel = surcharge || ambiance.reel;
  if (reel.type === 'actuel') {
    return { type: 'actuel', court: 'couleur actuelle',
      phrase: 'Home Assistant relit cette couleur sur le vrai sapin. Un effet lancé ailleurs (appli Govee…) ne lui est pas visible.' };
  }
  if (reel.type === 'script') {
    return { type: 'script', script: reel.script, court: 'script',
      phrase: 'Ambiance confiée au script « ' + reel.script + ' » : la carte ne sait pas ce que fait le vrai sapin.' };
  }
  if (!cap.luminosite && !cap.couleur && !cap.effets.length) {
    return { type: 'ecran', court: 'écran seulement',
      phrase: 'Ambiance et luminosité à l’écran seulement : Home Assistant ne sait qu’allumer et éteindre ce sapin.' };
  }
  if (reel.type === 'scene') {
    const scene = cap.effets.find((e) => normaliser(e) === normaliser(reel.scene));
    if (!scene) {
      return { type: 'ecran', court: 'écran seulement',
        phrase: 'À l’écran seulement : ce sapin ne propose pas de scène « ' + nomScene(reel.scene) + ' » à Home Assistant.' };
    }
    return { type: 'scene', scene, donnees: { effect: scene }, court: 'scène ' + nomScene(scene),
      phrase: surcharge ? 'Scène « ' + nomScene(scene) + ' » envoyée au vrai sapin ; son dessin peut différer de l’écran.' : ambiance.phrase };
  }
  if (reel.type === 'couleur') {
    const nom = reel.nom || (reel.rgb ? 'ton' : palette.unie);
    const phrase = PHRASE_COULEUR.replace('{couleur}', nom);
    if (!reel.rgb && palette.kelvin && cap.blanc) {
      const kelvin = borner(palette.kelvin, cap.kelvinMin, cap.kelvinMax);
      return { type: 'blanc', kelvin, donnees: { color_temp_kelvin: kelvin }, court: nom + ' uni', phrase };
    }
    if (cap.couleur) {
      const rgb = reel.rgb || palette.couleurs[0];
      return { type: 'couleur', rgb, donnees: { rgb_color: rgb }, court: nom + ' uni', phrase };
    }
    return { type: 'ecran', court: 'écran seulement',
      phrase: 'Ambiance à l’écran seulement : ce sapin ne reçoit pas de couleur de Home Assistant.' };
  }
  return { type: 'rien', court: 'écran seulement', phrase: surcharge ? PHRASE_ECRAN : ambiance.phrase };
}

// Ce que Home Assistant rapporte du vrai sapin contredit-il ce que l'ambiance lui a demandé ?
// Rend une courte description de l'état réel (« scène « meteor » », « une autre couleur ») ou null.
function ecartAvecLeReel(reel, entite) {
  const a = entite.attributes, effet = effetEnCours(entite);
  if (reel.type === 'scene') {
    if (effet === reel.scene) return null;
    return effet ? 'scène « ' + nomScene(effet) + ' »' : 'plus de scène « ' + nomScene(reel.scene) + ' » en cours';
  }
  if (reel.type !== 'couleur' && reel.type !== 'blanc') return null;
  if (effet) return 'scène « ' + nomScene(effet) + ' »';
  if (reel.type === 'blanc') {
    return a.color_mode === 'color_temp' && Math.abs((a.color_temp_kelvin || 0) - reel.kelvin) < 400 ? null : 'une autre couleur';
  }
  const rgb = a.rgb_color;
  if (a.color_mode === 'color_temp' || !rgb) return 'une autre couleur';
  const distance = Math.abs(rgb[0] - reel.rgb[0]) + Math.abs(rgb[1] - reel.rgb[1]) + Math.abs(rgb[2] - reel.rgb[2]);
  return distance > 90 ? 'une autre couleur' : null;
}

/* -------------------------------------------------------------------- 5. Dessin SVG et animation des LED */

// Repère du dessin (unités SVG) : l'étoile en haut, le cône de tiges, la base circulaire vue en légère plongée.
const VUE = { largeur: 160, hauteur: 300 };
const SOMMET = { x: 80, y: 54 };
const BASE = { y: 270, rx: 62, ry: 11 };
const ETOILE = { x: 80, y: 31, rayon: 20, creux: 8.5 };
const SVG_NS = 'http://www.w3.org/2000/svg';
const PLANCHER = 14;        // une LED « noire » reste visible comme une ampoule éteinte
let numeroDessin = 0;       // rend uniques les identifiants des dégradés SVG

const pointEtoile = (j) => {
  const angle = -Math.PI / 2 + (j * Math.PI) / 5, r = j % 2 ? ETOILE.creux : ETOILE.rayon;
  return [ETOILE.x + r * Math.cos(angle), ETOILE.y + r * Math.sin(angle)];
};

/*
 * Modèle : chaque LED est connue par sa tige, son rang sur la tige et l'angle de la tige autour de l'axe.
 * C'est ce qui permet de faire « tourner » une vague autour du cône sur un dessin plat : la couleur dépend
 * de l'angle, et les LED de l'arrière sont dessinées plus sombres et plus petites.
 * Seul le total de LED vient du produit ; leur répartition (tiges + étoile) est un choix de dessin.
 */
function creerLeds(total, tiges) {
  const parTige = Math.floor((total - 10) / tiges), leds = [];
  for (let k = 0; k < tiges; k++) {
    const angle = ((k + 0.25) / tiges) * TOUR;       // décalage : les tiges avant et arrière ne se superposent pas
    for (let r = 0; r < parTige; r++) {
      const pos = 0.05 + (0.95 * (r + 0.5)) / parTige, i = leds.length;
      leds.push({
        i, tige: k, rang: r, pos, tour: angle / TOUR, g1: alea(i, 1), g2: alea(i, 2),
        avant: 0.5 + 0.5 * Math.cos(angle),          // 0 = à l'arrière du cône, 1 = face à nous
        x: SOMMET.x + BASE.rx * pos * Math.sin(angle),
        y: SOMMET.y + (BASE.y - SOMMET.y) * pos + BASE.ry * pos * Math.cos(angle),
      });
    }
  }
  leds.sort((a, b) => a.avant - b.avant);            // l'arrière d'abord : l'avant se dessine par-dessus
  const reste = total - leds.length;                 // les LED restantes dessinent le contour de l'étoile
  for (let e = 0; e < reste; e++) {
    const p = (e / reste) * 10, j = Math.floor(p), f = p - j, a = pointEtoile(j), b = pointEtoile(j + 1), i = leds.length;
    leds.push({ i, tige: -1, rang: e, pos: 0, tour: e / reste, g1: alea(i, 1), g2: alea(i, 2), avant: 1, etoile: true,
      x: a[0] + (b[0] - a[0]) * f, y: a[1] + (b[1] - a[1]) * f });
  }
  return leds;
}

class Sapin {
  constructor(total, tiges) {
    const n = ++numeroDessin, f = (v) => v.toFixed(1);
    this.leds = creerLeds(total, tiges);
    let tigesSvg = '';
    for (let k = 0; k < tiges; k++) {
      const angle = ((k + 0.25) / tiges) * TOUR, devant = Math.cos(angle) > 0;
      tigesSvg += `<line x1="${SOMMET.x}" y1="${SOMMET.y}" x2="${f(SOMMET.x + BASE.rx * Math.sin(angle))}" y2="${f(BASE.y + BASE.ry * Math.cos(angle))}" opacity="${devant ? 0.9 : 0.5}"/>`;
    }
    const etoile = Array.from({ length: 10 }, (_, j) => pointEtoile(j).map(f).join(',')).join(' ');
    const cercles = this.leds.map((led) => `<circle cx="${f(led.x)}" cy="${f(led.y)}" r="${f(led.etoile ? 1.5 : 1.15 + 0.5 * led.avant)}"/>`).join('');
    this.element = document.createElementNS(SVG_NS, 'svg');
    this.element.setAttribute('viewBox', `0 0 ${VUE.largeur} ${VUE.hauteur}`);
    this.element.setAttribute('class', 'sapin');
    this.element.setAttribute('aria-hidden', 'true');
    this.element.innerHTML = `
      <defs><radialGradient id="lueur${n}">
        <stop offset="0" stop-color="currentColor" stop-opacity=".5"/><stop offset=".45" stop-color="currentColor" stop-opacity=".16"/>
        <stop offset="1" stop-color="currentColor" stop-opacity="0"/>
      </radialGradient></defs>
      <ellipse class="lueur-sol" cx="${SOMMET.x}" cy="${BASE.y + 2}" rx="${BASE.rx + 16}" ry="${BASE.ry + 13}" fill="url(#lueur${n})"/>
      <g class="structure" fill="none" stroke-linecap="round">
        <ellipse cx="${SOMMET.x}" cy="${BASE.y}" rx="${BASE.rx}" ry="${BASE.ry}" stroke-width="3.2"/>
        <g stroke-width="1.1">${tigesSvg}<line x1="${SOMMET.x}" y1="${SOMMET.y - 8}" x2="${SOMMET.x}" y2="${BASE.y}" opacity=".9"/></g>
      </g>
      <circle class="lueur-etoile" cx="${ETOILE.x}" cy="${ETOILE.y}" r="${ETOILE.rayon * 1.9}" fill="url(#lueur${n})"/>
      <polygon class="etoile" points="${etoile}" stroke-linejoin="round" stroke-width="1.6"/>
      <g class="leds" fill="currentColor" stroke="currentColor" stroke-opacity=".24" stroke-width="5.2" paint-order="stroke">${cercles}</g>`;
    this.cercles = Array.from(this.element.querySelectorAll('.leds circle'));
    this.lueurs = [this.element.querySelector('.lueur-sol'), this.element.querySelector('.lueur-etoile'), this.element.querySelector('.etoile')];
    this.dernieres = new Int32Array(this.leds.length + 3).fill(-1);      // dernière couleur écrite, par élément
    this.c = [0, 0, 0];
    this.c2 = [0, 0, 0];
  }

  // N'écrit dans le SVG que si la couleur a changé (à 4 niveaux près, invisible) : c'est ce qui coûte.
  _ecrire(index, element, r, v, b) {
    const code = ((r & 0xfc) << 16) | ((v & 0xfc) << 8) | (b & 0xfc);
    if (code === this.dernieres[index]) return;
    this.dernieres[index] = code;
    element.style.color = `rgb(${r & 0xfc},${v & 0xfc},${b & 0xfc})`;
  }

  /*
   * Dessine une image. scene = { ambiance, palette, t, intensite (0..1), ancienne?, anciennePalette?, melange? }
   * « ancienne » + « melange » (0..1) : fondu enchaîné depuis l'ambiance précédente.
   */
  peindre(scene) {
    const { ambiance, palette, t, ancienne, anciennePalette, melange } = scene, c = this.c, c2 = this.c2;
    const gain = 0.3 + 0.7 * scene.intensite;
    let sr = 0, sv = 0, sb = 0, er = 0, ev = 0, eb = 0, nEtoile = 0;
    this.element.classList.remove('eteint');
    for (let n = 0; n < this.leds.length; n++) {
      const led = this.leds[n];
      ambiance.animer(led, t, palette, c);
      if (ancienne) {
        ancienne.animer(led, t, anciennePalette, c2);
        c[0] = c2[0] + (c[0] - c2[0]) * melange; c[1] = c2[1] + (c[1] - c2[1]) * melange; c[2] = c2[2] + (c[2] - c2[2]) * melange;
      }
      const k = led.etoile ? Math.max(gain, 0.75) * 1.15 : gain * (0.5 + 0.5 * led.avant);
      const r = borner(c[0] * k, PLANCHER, 255) | 0, v = borner(c[1] * k, PLANCHER, 255) | 0, b = borner(c[2] * k, PLANCHER, 255) | 0;
      this._ecrire(n, this.cercles[n], r, v, b);
      if (led.etoile) { er += r; ev += v; eb += b; nEtoile++; } else if (led.pos > 0.6) { sr += r; sv += v; sb += b; }
    }
    // Lueur au sol = moyenne du bas du sapin ; étoile et son halo = moyenne de ses LED, ravivée.
    const bas = this.leds.length * 0.4 * 0.55, base = this.leds.length;
    this._ecrire(base, this.lueurs[0], Math.min(255, sr / bas) | 0, Math.min(255, sv / bas) | 0, Math.min(255, sb / bas) | 0);
    const vif = Math.min(1.6, 255 / Math.max(er, ev, eb, 1) * nEtoile);
    const r = (er / nEtoile * vif) | 0, v = (ev / nEtoile * vif) | 0, b = (eb / nEtoile * vif) | 0;
    this._ecrire(base + 1, this.lueurs[1], r, v, b);
    this._ecrire(base + 2, this.lueurs[2], r, v, b);
    this.lueurs[1].style.opacity = (0.72 + 0.28 * Math.sin(t * 2.1)).toFixed(2);
  }

  // Sapin éteint : les couleurs reviennent à celles de la feuille de style (ampoules grises, pas de lueur).
  eteindre() {
    this.element.classList.add('eteint');
    this.dernieres.fill(-1);
    for (const cercle of this.cercles) cercle.style.color = '';
    for (const lueur of this.lueurs) { lueur.style.color = ''; lueur.style.opacity = ''; }
  }
}

/* ------------------------------------------------------------------------------------------ 6. Apparence */

/*
 * Couleurs, rayons et polices viennent du thème Home Assistant (et des variables Mushroom quand le thème
 * les définit), pour que la carte ressemble à ses voisines. Seules les couleurs des LED sont fixées ici.
 */
const STYLE = `
  :host { display: block; height: 100%; --sapin-accent: var(--success-color, #43a047); --sapin-alerte: var(--warning-color, #ffa600);
    --sapin-rayon: var(--mush-control-border-radius, 12px); --sapin-pas: var(--mush-spacing, 12px);
    --sapin-voile: rgba(127, 127, 127, .14); --sapin-eteinte: rgba(127, 127, 127, .4); }
  @supports (color: color-mix(in srgb, red 50%, blue)) {
    :host { --sapin-voile: color-mix(in srgb, var(--primary-text-color) 8%, transparent);
      --sapin-eteinte: color-mix(in srgb, var(--primary-text-color) 26%, transparent); }
  }
  * { box-sizing: border-box; }
  button { font: inherit; color: inherit; margin: 0; -webkit-tap-highlight-color: transparent; }
  button:focus-visible, select:focus-visible, input:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
  ha-icon { display: block; }

  /* ---- carte compacte */
  ha-card { height: 100%; display: flex; flex-direction: column; gap: 8px; padding: var(--sapin-pas); overflow: hidden; container-type: inline-size; }
  .tete { display: flex; align-items: center; gap: var(--sapin-pas); flex: none; }
  .pastille { flex: none; width: 42px; height: 42px; display: grid; place-items: center; border-radius: var(--mush-icon-border-radius, 50%);
    background: var(--sapin-voile); color: var(--state-icon-color, var(--secondary-text-color)); --mdc-icon-size: 24px; transition: background-color .3s, color .3s; }
  .allume .pastille { color: var(--sapin-accent); background: rgba(67, 160, 71, .2); }
  @supports (color: color-mix(in srgb, red 50%, blue)) { .allume .pastille { background: color-mix(in srgb, var(--sapin-accent) 20%, transparent); } }
  .titres { flex: 1; min-width: 0; }
  .titre { font-size: var(--mush-card-primary-font-size, 14px); font-weight: var(--mush-card-primary-font-weight, 500); line-height: 20px; letter-spacing: .1px;
    color: var(--primary-text-color); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .sous-titre { font-size: var(--mush-card-secondary-font-size, 12px); line-height: 16px; color: var(--secondary-text-color);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .bouton-icone { flex: none; width: 44px; height: 44px; display: grid; place-items: center; border: 0; border-radius: 50%; background: none;
    color: var(--secondary-text-color); cursor: pointer; --mdc-icon-size: 24px; }
  .bouton-icone:active { background: var(--sapin-voile); }

  .corps { flex: 1; min-height: 196px; display: grid; grid-template-columns: minmax(84px, 40%) minmax(0, 1fr); gap: var(--sapin-pas); }
  .cote-sapin { display: flex; flex-direction: column; align-items: center; gap: 2px; min-height: 0; padding: 0; border: 0; background: none;
    border-radius: var(--sapin-rayon); cursor: pointer; }
  .cadre { position: relative; flex: 1; min-height: 0; width: 100%; }
  .sapin { position: absolute; inset: 0; width: 100%; height: 100%; display: block; overflow: visible; }
  .etat { flex: none; display: flex; align-items: center; gap: 6px; height: 20px; font-size: 12px; color: var(--secondary-text-color); }
  .etat i { width: 8px; height: 8px; border-radius: 50%; background: var(--disabled-text-color, #888); }
  .allume .etat i { background: var(--sapin-accent); box-shadow: 0 0 6px var(--sapin-accent); }
  .allume .etat { color: var(--primary-text-color); }
  .injoignable .etat i { background: var(--sapin-alerte); }

  .cote-reglages { display: flex; flex-direction: column; justify-content: center; gap: 10px; min-width: 0; }
  .marche { align-self: center; flex: none; width: 54px; height: 54px; display: grid; place-items: center; border: 0; border-radius: 50%; cursor: pointer;
    background: var(--sapin-voile); color: var(--secondary-text-color); --mdc-icon-size: 28px; transition: background-color .25s, color .25s, transform .1s; }
  .marche:active { transform: scale(.94); }
  .allume .marche { background: var(--primary-color); color: var(--text-primary-color, #fff); box-shadow: 0 2px 14px -2px var(--primary-color); }
  .marche[aria-busy="true"] { animation: attente 1s ease-in-out infinite; }
  @keyframes attente { 50% { opacity: .55; } }
  .marche:disabled { opacity: .4; cursor: default; }

  .choix { display: flex; align-items: center; gap: 6px; width: 100%; min-height: 44px; padding: 0 8px 0 12px; text-align: left; cursor: pointer;
    border: 1px solid var(--ha-card-border-color, var(--divider-color)); border-radius: var(--sapin-rayon); background: var(--sapin-voile);
    font-size: 14px; font-weight: 500; color: var(--primary-text-color); --mdc-icon-size: 20px; }
  .choix span { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .choix ha-icon { color: var(--secondary-text-color); }
  .nuancier { display: flex; height: 6px; border-radius: 3px; overflow: hidden; }
  .nuancier i { flex: 1; }
  .cote-reglages > .nuancier { margin: -4px 2px 0; }

  .luminosite { display: flex; flex-direction: column; }
  .ligne { display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--secondary-text-color); --mdc-icon-size: 20px; min-height: 20px; }
  .ligne b { margin-left: auto; font-size: 14px; font-weight: 500; color: var(--primary-text-color); font-variant-numeric: tabular-nums; }
  .marque { padding: 1px 6px; border-radius: 8px; background: var(--sapin-voile); font-size: 11px; line-height: 14px; white-space: nowrap; color: var(--secondary-text-color); }
  .marque.reel { color: var(--sapin-accent); }
  input[type="range"] { -webkit-appearance: none; appearance: none; display: block; width: 100%; height: 36px; margin: 0; padding: 0; background: none;
    cursor: pointer; touch-action: pan-y; --pct: 50%; --couleur-curseur: var(--slider-color, var(--primary-color)); }
  .luminosite input { height: 44px; margin: -6px 0 -8px; }
  input[type="range"]::-webkit-slider-runnable-track { height: 8px; border-radius: 4px;
    background: linear-gradient(to right, var(--couleur-curseur) var(--pct), var(--sapin-voile) var(--pct)); }
  input[type="range"]::-webkit-slider-thumb { -webkit-appearance: none; width: 22px; height: 22px; margin-top: -7px; border: 0; border-radius: 50%;
    background: var(--primary-text-color); box-shadow: 0 1px 5px rgba(0, 0, 0, .45); }
  input[type="range"]::-moz-range-track { height: 8px; border-radius: 4px; background: var(--sapin-voile); }
  input[type="range"]::-moz-range-progress { height: 8px; border-radius: 4px; background: var(--couleur-curseur); }
  input[type="range"]::-moz-range-thumb { width: 22px; height: 22px; border: 0; border-radius: 50%; background: var(--primary-text-color); }
  input[type="range"]:disabled { opacity: .45; cursor: default; }

  .verite { flex: none; display: flex; gap: 8px; align-items: flex-start; padding-top: 8px; border-top: 1px solid var(--divider-color);
    font-size: 12px; line-height: 16px; color: var(--secondary-text-color); --mdc-icon-size: 16px; min-height: 41px; }
  .verite ha-icon { flex: none; }
  .verite.alerte, .verite.alerte ha-icon { color: var(--sapin-alerte); }
  .verite.reel ha-icon, .verite.approx ha-icon { color: var(--sapin-accent); }

  /* le dessin du sapin */
  .structure { stroke: #000; }
  .leds, .eteint .lueur-etoile, .eteint .lueur-sol { color: var(--sapin-eteinte); }
  .lueur-sol { color: transparent; }
  .lueur-etoile { color: transparent; }
  .etoile { color: var(--sapin-eteinte); fill: currentColor; fill-opacity: .3; stroke: currentColor; }
  .eteint .lueur-etoile, .eteint .lueur-sol { opacity: 0; }
  .eteint .leds { stroke-opacity: 0; }

  /* carte étroite (demi-colonne) : on resserre sans rien cacher d'essentiel */
  @container (max-width: 300px) {
    .corps { grid-template-columns: 84px minmax(0, 1fr); gap: 8px; }
    .marche { width: 48px; height: 48px; }
    .sous-titre { display: none; }
  }

  /* ---- menu des ambiances et vue détaillée : des <dialog>, donc au-dessus de tout, sans rien ajouter au tableau de bord */
  dialog { padding: 0; margin: 0; color: var(--primary-text-color); border: 1px solid var(--ha-card-border-color, var(--divider-color));
    background: linear-gradient(var(--ha-card-background, var(--card-background-color)), var(--ha-card-background, var(--card-background-color))), var(--primary-background-color);
    box-shadow: 0 12px 40px rgba(0, 0, 0, .5); font-family: inherit; max-width: none; max-height: none; }
  dialog[open] { animation: apparaitre .18s ease-out; }
  @keyframes apparaitre { from { opacity: 0; transform: translateY(6px); } }
  dialog.menu { position: fixed; border-radius: var(--ha-card-border-radius, 12px); overflow-y: auto; overscroll-behavior: contain; padding: 6px; }
  dialog.menu::backdrop { background: rgba(0, 0, 0, .25); }
  .option { display: grid; grid-template-columns: 34px 1fr auto; align-items: center; gap: 10px; width: 100%; min-height: 46px; padding: 4px 10px;
    border: 0; border-radius: calc(var(--sapin-rayon) - 2px); background: none; text-align: left; cursor: pointer; font-size: 14px; }
  .option small { font-size: 11px; color: var(--secondary-text-color); white-space: nowrap; }
  .option[aria-selected="true"] { background: var(--sapin-voile); font-weight: 500; }
  .option:active { background: var(--sapin-voile); }

  dialog.detail { inset: 0; margin: auto; width: min(980px, calc(100vw - 48px)); height: min(700px, calc(100dvh - 48px));
    border-radius: calc(var(--ha-card-border-radius, 12px) + 6px); overflow: hidden; }
  dialog.detail[open] { display: grid; grid-template: "tete tete" auto "sapin reglages" minmax(0, 1fr) / minmax(250px, 36%) minmax(0, 1fr); }
  dialog.detail::backdrop { background: rgba(0, 0, 0, .62); }
  .d-tete { grid-area: tete; display: flex; align-items: center; gap: var(--sapin-pas); padding: 12px 12px 12px 20px; border-bottom: 1px solid var(--divider-color); }
  .d-tete .titre { font-size: 18px; line-height: 24px; }
  .d-sapin { grid-area: sapin; display: flex; flex-direction: column; align-items: center; gap: 10px; min-height: 0; padding: 16px 16px 14px;
    background: radial-gradient(ellipse 80% 50% at 50% 78%, var(--sapin-voile), transparent); }
  .d-sapin .cote-sapin { flex: 1; width: 100%; cursor: default; }
  .d-sapin .etat { font-size: 14px; }
  .d-verite { width: 100%; padding: 10px 12px; border-radius: var(--sapin-rayon); background: var(--sapin-voile); font-size: 13px; line-height: 18px; }
  .d-verite .verite { border: 0; padding: 0; min-height: 0; font-size: 13px; line-height: 18px; color: var(--primary-text-color); --mdc-icon-size: 18px; }
  .d-verite p { margin: 6px 0 0 26px; font-size: 12px; line-height: 16px; color: var(--secondary-text-color); }
  .d-reglages { grid-area: reglages; overflow-y: auto; overscroll-behavior: contain; padding: 14px 20px 20px; display: flex; flex-direction: column; gap: 18px;
    border-left: 1px solid var(--divider-color); }
  .d-reglages h3 { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin: 0 0 8px; font-size: 14px; font-weight: 500; color: var(--primary-text-color); }
  .d-reglages p { margin: 0 0 8px; font-size: 12px; line-height: 16px; color: var(--secondary-text-color); }
  .rangee { display: flex; align-items: center; gap: 14px; }
  .rangee .luminosite { flex: 1; min-width: 0; }
  .capacites { display: flex; flex-wrap: wrap; gap: 6px; }
  .capacites span { display: flex; align-items: center; gap: 4px; padding: 3px 8px 3px 6px; border-radius: 10px; background: var(--sapin-voile);
    font-size: 12px; line-height: 16px; color: var(--secondary-text-color); --mdc-icon-size: 14px; }
  .capacites .oui { color: var(--primary-text-color); }
  .capacites .oui ha-icon { color: var(--sapin-accent); }
  .grille { display: grid; grid-template-columns: repeat(auto-fill, minmax(158px, 1fr)); gap: 8px; }
  .tuile { display: flex; flex-direction: column; gap: 4px; min-height: 76px; padding: 10px 12px; text-align: left; cursor: pointer;
    border: 1px solid var(--ha-card-border-color, var(--divider-color)); border-radius: var(--sapin-rayon); background: var(--sapin-voile); }
  .tuile b { font-size: 14px; font-weight: 500; }
  .tuile small { font-size: 12px; line-height: 15px; color: var(--secondary-text-color); }
  .tuile small.reel-court { margin-top: auto; font-size: 11px; }
  .tuile[aria-pressed="true"], .puce[aria-pressed="true"] { border-color: var(--primary-color); box-shadow: inset 0 0 0 1px var(--primary-color); }
  .puces { display: flex; flex-wrap: wrap; gap: 8px; }
  .puce { display: flex; align-items: center; gap: 8px; min-height: 44px; padding: 0 14px; cursor: pointer; font-size: 13px;
    border: 1px solid var(--ha-card-border-color, var(--divider-color)); border-radius: 22px; background: var(--sapin-voile); --mdc-icon-size: 20px; }
  .puce .nuancier { width: 30px; }
  .reglage { display: flex; align-items: center; gap: 12px; min-height: 44px; font-size: 13px; }
  .reglage > span { flex: none; min-width: 64px; color: var(--secondary-text-color); }
  .reglage input[type="range"] { flex: 1; height: 44px; }
  .reglage b { flex: none; min-width: 44px; text-align: right; font-weight: 500; font-variant-numeric: tabular-nums; }
  .bascule { flex: none; position: relative; width: 52px; height: 44px; padding: 0; border: 0; background: none; cursor: pointer; }
  .bascule::before { content: ""; position: absolute; left: 4px; right: 4px; top: 12px; height: 20px; border-radius: 10px; background: var(--sapin-voile);
    border: 1px solid var(--divider-color); transition: background-color .2s; }
  .bascule::after { content: ""; position: absolute; left: 7px; top: 15px; width: 14px; height: 14px; border-radius: 50%; background: var(--secondary-text-color);
    transition: transform .2s, background-color .2s; }
  .bascule[aria-checked="true"]::before { background: var(--switch-checked-color, var(--primary-color)); }
  .bascule[aria-checked="true"]::after { transform: translateX(24px); background: var(--text-primary-color, #fff); }
  select { min-height: 44px; padding: 0 10px; border-radius: var(--sapin-rayon); border: 1px solid var(--ha-card-border-color, var(--divider-color));
    background: var(--sapin-voile); color: var(--primary-text-color); font: inherit; font-size: 13px; }
  select option { color: #111; }
  .filtre { width: 100%; box-sizing: border-box; min-height: 44px; margin: 0 0 10px; padding: 0 14px; border-radius: var(--sapin-rayon);
    border: 1px solid var(--ha-card-border-color, var(--divider-color)); background: var(--sapin-voile); color: var(--primary-text-color); font: inherit; font-size: 14px; }
  .commande { font-size: 11px; line-height: 15px; color: var(--secondary-text-color); overflow-wrap: anywhere; }

  /* téléphone : plein écran, le sapin reste en haut, les réglages défilent dessous */
  @media (max-width: 700px) {
    dialog.detail { width: 100vw; height: 100dvh; border: 0; border-radius: 0; }
    dialog.detail[open] { grid-template: "tete" auto "sapin" auto "reglages" minmax(0, 1fr) / minmax(0, 1fr);
      padding: var(--safe-area-inset-top, env(safe-area-inset-top, 0px)) 0 var(--safe-area-inset-bottom, env(safe-area-inset-bottom, 0px)); }
    .d-sapin { flex-direction: row; align-items: stretch; padding: 10px 12px; gap: 10px; }
    .d-sapin .cote-sapin { flex: none; width: 34%; height: 30dvh; cursor: default; }
    .d-verite { flex: 1; min-width: 0; align-self: center; }
    .d-reglages { border-left: 0; border-top: 1px solid var(--divider-color); padding: 14px 16px 24px; }
    .grille { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
  @media (prefers-reduced-motion: reduce) {
    dialog[open], .marche[aria-busy="true"] { animation: none; }
    * { transition: none !important; }
  }
`;

/* -------------------------------------------------------------------------------------------- 7. La carte */

const AIDE_PAR_DEFAUT = 'input_select.sapin_ambiance';   // helper suivi d'office s'il existe (commandes vocales)
// Mode « piloté » : quand Home Assistant a les scripts du sapin (créés par sapin_setup.py), ce sont eux qui envoient
// les ambiances et les scènes Govee au vrai sapin et qui retiennent la dernière demande. La carte les appelle et
// affiche ce qu'ils ont noté : elle ne décide plus elle-même de ce que reçoit le sapin.
const SCRIPT_AMBIANCE = 'sapin_ambiance', SCRIPT_SCENE = 'sapin_scene';
const AIDE_SCENE = 'input_text.sapin_scene', AIDE_REEL = 'input_text.sapin_reel', AIDE_HEURE = 'input_datetime.sapin_demande';
const CHOIX_SCENE = 'Scène Govee';
const DELAI_SCRIPT = 25000;   // ms laissés au script pour répondre (l'appel à Govee peut durer une quinzaine de secondes)
const REGLAGES_DEFAUT = { ambiance: 'arc_en_ciel', palette: 'auto', vitesse: 1, luminosite: 0.8, auto: false, autoMinutes: 5 };
const DELAI_REFLET = 35000;  // ms : Home Assistant relit le sapin toutes les 30 s ; avant, son état peut dater
const DUREE_FONDU = 700;      // ms, fondu enchaîné entre deux ambiances
const IMAGES_DETAIL = 30;     // images par seconde au plus dans la vue détaillée (la carte : clé « fps », 24 par défaut)
const nuancier = (couleurs) => `<span class="nuancier">${couleurs.map((c) => `<i style="background:rgb(${c.join(',')})"></i>`).join('')}</span>`;

class SapinNoelCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this._reglages = { ...REGLAGES_DEFAUT };
    this._notes = [];
    this._pilote = false;
    this._cap = lireCapacites(undefined);
    this._temps = 0;            // temps d'animation (secondes × vitesse)
    this._images = 0;           // images dessinées depuis la création (pour diagnostic())
    this._visible = false;      // la carte est-elle dans la partie visible de la page ?
    this._tic = this._tic.bind(this);
    this._surPageVisible = () => this._regler();
    this._surMouvement = () => this._regler();
  }

  /* ---- ce que Home Assistant attend d'une carte */

  static getStubConfig(hass) {
    const lampes = Object.keys(hass.states).filter((id) => id.startsWith('light.'));
    return { entity: lampes.find((id) => /h6840|sapin/.test(id)) || lampes[0] || 'light.h6840' };
  }

  // Formulaire de l'éditeur visuel (les clés avancées « commandes », « tiges », « leds », « fps » restent en YAML).
  static getConfigForm() {
    const libelles = { entity: 'Lampe du sapin', name: 'Titre', subtitle: 'Sous-titre',
      mood_entity: 'Helper d’ambiance (facultatif, pour la voix)', navigation_path: 'Page ouverte par le chevron (facultatif)' };
    return {
      schema: [
        { name: 'entity', required: true, selector: { entity: { domain: 'light' } } },
        { name: 'name', selector: { text: {} } },
        { name: 'subtitle', selector: { text: {} } },
        { name: 'mood_entity', selector: { entity: { domain: ['input_select', 'input_text'] } } },
        { name: 'navigation_path', selector: { navigation: {} } },
      ],
      computeLabel: (champ) => libelles[champ.name],
    };
  }

  setConfig(config) {
    if (!config || typeof config.entity !== 'string' || !config.entity.startsWith('light.')) {
      throw new Error('sapin-noel-card : indiquer « entity: light.… » (la lampe du sapin).');
    }
    if (config.mood_entity && !/^input_(select|text)\./.test(config.mood_entity)) {
      throw new Error('sapin-noel-card : « mood_entity » doit être un input_select ou un input_text.');
    }
    const commandes = {};
    for (const [id, c] of Object.entries(config.commandes || {})) {
      if (!AMBIANCES.some((a) => a.id === id)) throw new Error(`sapin-noel-card : ambiance inconnue dans « commandes » : ${id}. Connues : ${AMBIANCES.map((a) => a.id).join(', ')}.`);
      if (c && typeof c.scene === 'string') commandes[id] = { type: 'scene', scene: c.scene };
      else if (c && typeof c.script === 'string' && c.script.startsWith('script.')) commandes[id] = { type: 'script', script: c.script };
      else if (c && Array.isArray(c.couleur) && c.couleur.length === 3) commandes[id] = { type: 'couleur', rgb: c.couleur.map((v) => borner(Number(v) || 0, 0, 255)) };
      else if (c && c.rien) commandes[id] = { type: 'rien' };
      else throw new Error(`sapin-noel-card : « commandes.${id} » attend scene: nom, script: script.xxx, couleur: [r, v, b] ou rien: true.`);
    }
    this._config = { ...config, commandes };
    this._ips = borner(Number(config.fps) || 24, 5, 60);
    this._cle = 'sapin-noel-card:' + config.entity;
    try { Object.assign(this._reglages, JSON.parse(localStorage.getItem(this._cle) || '{}')); } catch (_) { /* stockage indisponible : réglages par défaut */ }
    const r = this._reglages, nombre = (v, min, max, defaut) => (typeof v === 'number' && v >= min && v <= max ? v : defaut);
    r.vitesse = nombre(r.vitesse, 0.25, 3, REGLAGES_DEFAUT.vitesse);
    r.luminosite = nombre(r.luminosite, 0, 1, REGLAGES_DEFAUT.luminosite);
    r.autoMinutes = [1, 5, 15, 30, 60].includes(r.autoMinutes) ? r.autoMinutes : REGLAGES_DEFAUT.autoMinutes;
    r.auto = r.auto === true;
    if (typeof r.palette !== 'string') r.palette = REGLAGES_DEFAUT.palette;
    if (typeof r.choix !== 'string') delete r.choix;
    if (typeof r.ambiance !== 'string' || !trouverAmbiance(r.ambiance)) r.ambiance = REGLAGES_DEFAUT.ambiance;
    this._construire();
    this._dejaLu = false;          // nouvelle configuration : relire le vrai sapin
    this._aideVue = undefined;
    if (this._hass) this.hass = this._hass;
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._config) return;
    if (!this._config.mood_entity && hass.states[AIDE_PAR_DEFAUT]) this._config = { ...this._config, mood_entity: AIDE_PAR_DEFAUT };
    const entite = hass.states[this._config.entity];
    const pilote = !!(hass.services.script && hass.services.script[SCRIPT_AMBIANCE] && hass.states[AIDE_PAR_DEFAUT]);
    const aide = pilote ? hass.states[AIDE_PAR_DEFAUT] : this._config.mood_entity ? hass.states[this._config.mood_entity] : undefined;
    const notes = [hass.states[AIDE_SCENE], hass.states[AIDE_REEL], hass.states[AIDE_HEURE]];
    if (entite === this._entite && aide === this._aide && pilote === this._pilote && this._dejaLu
      && notes.every((n, i) => n === this._notes[i])) return;   // rien de neuf pour cette carte
    const avant = this._entite;
    if (pilote && (aide !== this._aide || notes[1] !== this._notes[1])) this._erreur = null;   // une demande plus récente a abouti
    this._entite = entite;
    this._aide = aide;
    this._notes = notes;
    this._pilote = pilote;
    this._cap = lireCapacites(entite);
    this._suivre(avant);
    this._dejaLu = true;
    this._occupe = false;
    this._rafraichir();
  }

  getCardSize() { return 7; }

  // Vue « sections » : une colonne entière, 6 rangées (376 px) ; réductible à 5 rangées et à 2/3 de colonne.
  getGridOptions() { return { columns: 12, rows: 6, min_columns: 8, min_rows: 5 }; }

  connectedCallback() {
    this._observateur = new IntersectionObserver((entrees) => {
      this._visible = entrees[entrees.length - 1].isIntersecting;
      this._regler();
    });
    this._observateur.observe(this);
    this._mouvement = window.matchMedia('(prefers-reduced-motion: reduce)');
    this._mouvement.addEventListener('change', this._surMouvement);
    document.addEventListener('visibilitychange', this._surPageVisible);
    this._regler();
  }

  // Retrait de la carte : plus aucune image demandée, plus aucun minuteur, plus aucun écouteur hors de la carte.
  disconnectedCallback() {
    this._observateur.disconnect();
    this._mouvement.removeEventListener('change', this._surMouvement);
    document.removeEventListener('visibilitychange', this._surPageVisible);
    this._visible = false;
    clearTimeout(this._refletMinuteur);
    clearTimeout(this._erreurMinuteur);
    for (const dialogue of this.shadowRoot.querySelectorAll('dialog[open]')) dialogue.close();
    this._regler();
  }

  // Pour vérifier le comportement (console du navigateur, banc d'essai) : l'animation tourne-t-elle, combien d'images ?
  diagnostic() {
    return { images: this._images, animation: !!this._image, minuteurAuto: !!this._minuteur, visible: this._visible,
      detail: this._detailOuvert(), ambiance: this._reglages.ambiance, derniereCommande: this._derniereCommande || null };
  }

  /* ---- construction (une seule fois par configuration) */

  _construire() {
    const c = this._config;
    this._sapin = new Sapin(Number(c.leds) || 316, Number(c.tiges) || 12);
    this._sapinDetail = null;      // créé à la première ouverture de la vue détaillée
    this.shadowRoot.innerHTML = `<style>${STYLE}</style>
      <ha-card>
        <div class="tete">
          <div class="pastille"><ha-icon icon="${echapper(c.icon || 'mdi:pine-tree')}"></ha-icon></div>
          <div class="titres"><div class="titre"></div><div class="sous-titre"></div></div>
          <button class="bouton-icone" data-action="chevron" aria-label="Vue détaillée du sapin"><ha-icon icon="mdi:chevron-right"></ha-icon></button>
        </div>
        <div class="corps">
          <button class="cote-sapin" data-action="detail" aria-label="Ouvrir la vue détaillée du sapin">
            <div class="cadre"></div>
            <div class="etat"><i></i><span></span></div>
          </button>
          <div class="cote-reglages">
            <button class="marche" data-action="marche" aria-label="Allumer ou éteindre le sapin"><ha-icon icon="mdi:power"></ha-icon></button>
            <button class="choix" data-action="menu" aria-haspopup="listbox" aria-label="Choisir l’ambiance"><span></span><ha-icon icon="mdi:chevron-down"></ha-icon></button>
            <span class="nuancier" data-role="nuancier"></span>
            ${this._gabaritLuminosite()}
          </div>
        </div>
        <div class="verite" role="status"><ha-icon></ha-icon><span></span></div>
      </ha-card>
      <dialog class="menu" aria-label="Ambiances"></dialog>
      <dialog class="detail" aria-label="Sapin de Noël : vue détaillée"></dialog>`;
    const racine = this.shadowRoot;
    racine.querySelector('.cadre').append(this._sapin.element);
    racine.addEventListener('click', (e) => this._surClic(e));
    racine.addEventListener('input', (e) => this._surSaisie(e, false));
    racine.addEventListener('change', (e) => this._surSaisie(e, true));
    for (const dialogue of racine.querySelectorAll('dialog')) dialogue.addEventListener('close', () => this._regler());
    this._rafraichir();
  }

  _gabaritLuminosite() {
    return `<div class="luminosite">
      <div class="ligne"><ha-icon icon="mdi:white-balance-sunny"></ha-icon><span class="marque" data-role="marque-luminosite"></span><b data-role="pct"></b></div>
      <input type="range" min="1" max="100" step="1" data-reglage="luminosite" aria-label="Luminosité">
    </div>`;
  }

  // La vue détaillée est construite à sa première ouverture : rien ne pèse sur le tableau de bord avant.
  _construireDetail() {
    this._sapinDetail = new Sapin(Number(this._config.leds) || 316, Number(this._config.tiges) || 12);
    const detail = this.shadowRoot.querySelector('dialog.detail');
    const palettes = [['auto', 'Celle de l’ambiance', null], ...Object.entries(PALETTES).map(([id, p]) => [id, p.nom, p.couleurs])];
    detail.innerHTML = `
      <div class="d-tete">
        <div class="pastille"><ha-icon icon="${echapper(this._config.icon || 'mdi:pine-tree')}"></ha-icon></div>
        <div class="titres"><div class="titre"></div><div class="sous-titre"></div></div>
        <button class="bouton-icone" data-action="fermer" aria-label="Fermer"><ha-icon icon="mdi:close"></ha-icon></button>
      </div>
      <div class="d-sapin">
        <div class="cote-sapin"><div class="cadre"></div><div class="etat"><i></i><span></span></div></div>
        <div class="d-verite"><div class="verite" role="status"><ha-icon></ha-icon><span></span></div><p data-role="explication"></p></div>
      </div>
      <div class="d-reglages">
        <section>
          <div class="rangee">
            <button class="marche" data-action="marche" aria-label="Allumer ou éteindre le sapin"><ha-icon icon="mdi:power"></ha-icon></button>
            ${this._gabaritLuminosite()}
          </div>
        </section>
        <section>
          <h3>Ce que Home Assistant sait piloter sur ce sapin</h3>
          <div class="capacites"></div>
          <div class="commande" data-role="commande"></div>
        </section>
        <section>
          <h3>Ambiances <span class="marque" data-role="marque-ambiances"></span></h3>
          <div class="grille" data-role="tuiles"></div>
        </section>
        <section data-role="bloc-scenes" hidden>
          <h3><span data-role="titre-scenes"></span> <span class="marque reel">vrai sapin</span></h3>
          <p data-role="texte-scenes"></p>
          <input class="filtre" type="search" data-reglage="filtre" placeholder="Chercher une scène" aria-label="Chercher une scène" hidden>
          <div class="puces" data-role="scenes"></div>
        </section>
        <section>
          <h3>Animation <span class="marque">à l’écran</span></h3>
          <div class="reglage"><span>Vitesse</span><input type="range" min="25" max="300" step="5" data-reglage="vitesse" aria-label="Vitesse de l’animation à l’écran"><b data-role="vitesse"></b></div>
          <h3>Palette <span class="marque" data-role="marque-palette"></span></h3>
          <div class="puces">${palettes.map(([id, nom, couleurs]) => `<button class="puce" data-palette="${id}">${couleurs ? nuancier(couleurs) : ''}${nom}</button>`).join('')}</div>
        </section>
        <section>
          <h3>Mode automatique <span class="marque" data-role="marque-auto"></span></h3>
          <div class="reglage">
            <button class="bascule" role="switch" data-action="auto" aria-label="Changer d’ambiance automatiquement"></button>
            <label>Nouvelle ambiance toutes les
              <select data-reglage="autoMinutes" aria-label="Intervalle du mode automatique">${[1, 5, 15, 30, 60].map((m) => `<option value="${m}">${m} min</option>`).join('')}</select>
            </label>
          </div>
          <p>Fonctionne tant que cette carte est affichée sur cet écran.</p>
          <button class="puce" data-action="hasard"><ha-icon icon="mdi:dice-5-outline"></ha-icon>Une ambiance au hasard</button>
        </section>
      </div>`;
    detail.querySelector('.cadre').append(this._sapinDetail.element);
  }

  /* ---- suivre ce qui se passe ailleurs (voix, scripts, application du fabricant vue par Home Assistant) */

  _suivre(avant) {
    if (this._config.mood_entity) {
      // Le helper dit quelle ambiance a été demandée ailleurs (commande vocale, autre écran).
      const texte = this._aide ? this._aide.state : null;
      if (texte !== this._aideVue) {
        const premiereLecture = this._aideVue === undefined;
        this._aideVue = texte;
        if (!premiereLecture && !this._pilote) this._attendreReflet();   // une commande vient de partir vers le sapin
      }
    }
    this._aligner(avant);
  }

  // L'ambiance demandée en dernier : par la voix ou un autre écran (helper), sinon sur cette carte.
  _demandee() {
    const aide = this._config.mood_entity && this._aide ? ambianceDepuisTexte(this._aide.state) : null;
    return aide || trouverAmbiance(this._reglages.choix);
  }

  // Cette ambiance est-elle compatible avec ce que Home Assistant relit sur le vrai sapin ?
  _coherente(ambiance, demandee) {
    const reel = this._reel(ambiance);
    if (reel.type === 'couleur' || reel.type === 'blanc') return !ecartAvecLeReel(reel, this._entite);
    // Une scène sans effet annoncé : Home Assistant l'oublie en redémarrant, le sapin la joue peut-être encore.
    if (reel.type === 'scene') return !!demandee && ambiance.id === demandee.id && !this._sceneAnnulee;
    return true;
  }

  // Met l'écran d'accord avec le vrai sapin : sa scène, l'ambiance demandée si elle lui correspond, sinon sa couleur.
  _aligner(avant) {
    if (!this._cap.joignable || !this._cap.allume) return;
    const effet = effetEnCours(this._entite);
    if (effet) this._sceneAnnulee = false;
    else if (avant && avant.state === 'on' && effetEnCours(avant)) this._sceneAnnulee = true;   // une couleur a été choisie ailleurs
    if (performance.now() < (this._refletFin || 0)) return;
    if (this._pilote) {
      // Les scripts ont noté la dernière demande : c'est elle que l'écran montre, sur tous les appareils.
      const choix = this._aide ? this._aide.state : '', ambiance = ambianceDepuisTexte(choix), scene = this._note(0);
      if (ambiance) { this._changerAmbiance(ambiance.id); return; }
      if (choix === CHOIX_SCENE && scene) { this._changerAmbiance('scene:' + scene); return; }
      this._changerAmbiance(AMBIANCE_UNIE.id);   // réglé ailleurs : la couleur relue (l'effet, lui, ne se relit pas)
      return;
    }
    if (effet) {
      this._changerAmbiance((AMBIANCES.find((a) => this._reel(a).scene === effet) || ambianceDeScene(effet)).id);
      return;
    }
    const demandee = this._demandee();
    const gardee = [demandee, this._ambiance()].find((a) => a && this._coherente(a, demandee));
    this._changerAmbiance((gardee || AMBIANCE_UNIE).id);
  }

  // Après une commande, on attend que Home Assistant ait relu le sapin avant de comparer de nouveau.
  _attendreReflet(delai = DELAI_REFLET) {
    this._refletFin = performance.now() + delai;
    clearTimeout(this._refletMinuteur);
    this._refletMinuteur = setTimeout(() => { this._aligner(); this._rafraichir(); }, delai + 300);
  }

  // Ce que reçoit le vrai sapin pour une ambiance, en quelques mots (menus et tuiles).
  _court(ambiance) { return this._pilote ? this._annonce(ambiance) || 'écran seulement' : this._reel(ambiance).court; }

  // Texte noté par les scripts (0 : scène Govee demandée, 1 : ce qui a été demandé au sapin) ; vide si rien.
  _note(rang) {
    const etat = this._notes[rang] ? this._notes[rang].state : '';
    return etat === 'unknown' || etat === 'unavailable' ? '' : etat;
  }

  // Ce que le script des ambiances annonce pour une ambiance (« scène Govee Snowfall », « rouge uni »...).
  _annonce(ambiance) {
    const champs = this._hass.services.script[SCRIPT_AMBIANCE].fields || {};
    const options = (((champs.ambiance || {}).selector || {}).select || {}).options || [];
    const option = options.find((o) => o && o.value === ambiance.nom);
    return option && option.label.includes(' — ') ? option.label.split(' — ')[1] : '';
  }

  // Les scènes que le script sait lancer sur le vrai sapin (scènes de l'appli Govee et effets DIY enregistrés).
  _scenesGovee() {
    const script = this._pilote && this._hass.services.script[SCRIPT_SCENE];
    const options = script ? ((((script.fields || {}).scene || {}).selector || {}).select || {}).options || [] : [];
    return options.map((o) => (typeof o === 'string' ? o : o.value));
  }

  /* ---- état courant */

  _ambiance() { return trouverAmbiance(this._reglages.ambiance) || AMBIANCES[0]; }

  _palette(ambiance = this._ambiance()) {
    if (ambiance.id === AMBIANCE_UNIE.id) return { nom: 'Couleur du sapin', unie: 'couleur actuelle', couleurs: [couleurReelle(this._entite)] };
    return PALETTES[this._reglages.palette] || PALETTES[ambiance.palette];
  }

  _reel(ambiance = this._ambiance()) {
    return resoudreReel(ambiance, this._palette(ambiance), this._cap, this._config.commandes[ambiance.id]);
  }

  // Luminosité montrée (0..1) : celle du vrai sapin si Home Assistant la connaît, sinon le réglage d'écran.
  _luminosite() {
    if (this._glisse != null) return this._glisse;
    const attente = this._attenteLuminosite;
    if (attente && performance.now() < attente.fin) return attente.valeur;   // le temps que le sapin confirme
    if (this._cap.luminosite && this._cap.allume && this._entite.attributes.brightness != null) return this._entite.attributes.brightness / 255;
    return this._reglages.luminosite;
  }

  _detailOuvert() { return this.shadowRoot.querySelector('dialog.detail').open; }

  _enregistrer() {
    try { localStorage.setItem(this._cle, JSON.stringify(this._reglages)); } catch (_) { /* stockage indisponible : tant pis */ }
  }

  // La ligne « vrai sapin » : ce que le sapin du jardin fait réellement, d'après Home Assistant.
  _verite() {
    const cap = this._cap;
    if (!cap.existe) return { ton: 'alerte', icone: 'mdi:alert-circle-outline', texte: `Entité ${this._config.entity} introuvable dans Home Assistant.` };
    if (this._erreur) return { ton: 'alerte', icone: 'mdi:alert-circle-outline', texte: (this._pilote ? '' : 'Commande refusée par Home Assistant : ') + this._erreur };
    if (!cap.joignable) return { ton: 'alerte', icone: 'mdi:lan-disconnect', texte: 'Home Assistant ne joint plus le vrai sapin : l’écran reste éteint.' };
    if (!cap.allume) return { ton: 'eteint', icone: 'mdi:power-sleep', texte: 'Le vrai sapin est éteint, comme à l’écran.' };
    if (this._pilote && this._ambiance().id !== AMBIANCE_UNIE.id) {
      if (performance.now() < (this._refletFin || 0)) return { ton: 'approx', icone: 'mdi:send-clock-outline', texte: 'Demande envoyée au sapin…' };
      const demande = this._note(1), instant = this._notes[2] && this._notes[2].attributes.timestamp;
      const heure = instant ? new Date(instant * 1000).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' }) : '';
      if (demande) return { ton: 'reel', icone: 'mdi:check-circle-outline', texte: `Demandé au sapin${heure ? ' à ' + heure : ''} : ${demande}.` };
      return { ton: 'approx', icone: 'mdi:help-circle-outline', texte: 'Aucune demande notée : Home Assistant ne sait pas ce que joue le sapin.' };
    }
    const reel = this._reel();
    if (reel.type === 'actuel' && !couleurRelue(this._entite)) {
      return { ton: 'approx', icone: 'mdi:help-circle-outline',
        texte: 'Home Assistant ne relit pas de couleur sur le sapin : scintillement par défaut à l’écran. Un effet lancé ailleurs ne lui est pas visible.' };
    }
    if (reel.type === 'scene' && !effetEnCours(this._entite) && performance.now() >= (this._refletFin || 0)) {
      return { ton: 'approx', icone: 'mdi:help-circle-outline',
        texte: `Home Assistant ne sait pas relire l’effet du sapin : rechoisir « ${this._ambiance().nom} » pour être sûr qu’il le joue.` };
    }
    const ecart = performance.now() < (this._refletFin || 0) ? null : ecartAvecLeReel(reel, this._entite);
    if (ecart) {
      return { ton: 'alerte', icone: 'mdi:alert-circle-outline',
        texte: `D’après Home Assistant, le vrai sapin est sur autre chose (${ecart}). Rechoisir l’ambiance pour la lui envoyer.` };
    }
    const tons = { scene: ['reel', 'mdi:check-circle-outline'], couleur: ['approx', 'mdi:approximately-equal'], blanc: ['approx', 'mdi:approximately-equal'],
      script: ['ecran', 'mdi:script-text-outline'], rien: ['ecran', 'mdi:monitor'], ecran: ['ecran', 'mdi:monitor'],
      actuel: ['reel', 'mdi:lightbulb-on-outline'] };
    return { ton: tons[reel.type][0], icone: tons[reel.type][1], texte: reel.phrase };
  }

  /* ---- affichage */

  _rafraichir() {
    if (!this._config || !this.shadowRoot.querySelector('ha-card')) return;
    const racine = this.shadowRoot, cap = this._cap, ambiance = this._ambiance(), verite = this._verite();
    const pour = (selecteur, action) => racine.querySelectorAll(selecteur).forEach(action);
    const appareil = this._hass && this._hass.entities && this._hass.devices
      && this._hass.devices[(this._hass.entities[this._config.entity] || {}).device_id];
    const modele = appareil && [appareil.manufacturer, appareil.model || appareil.model_id].filter(Boolean).join(' ');
    const sousTitre = this._config.subtitle || modele || (this._entite && this._entite.attributes.friendly_name) || this._config.entity;
    pour('.titre', (e) => { e.textContent = this._config.name || 'Sapin de Noël'; });
    pour('.sous-titre', (e) => { e.textContent = sousTitre; });

    const etat = !cap.existe ? 'Introuvable' : !cap.joignable ? 'Indisponible' : cap.allume ? 'Allumé' : 'Éteint';
    pour('ha-card, dialog.detail', (e) => { e.classList.toggle('allume', cap.allume); e.classList.toggle('injoignable', !cap.joignable); });
    pour('.etat span', (e) => { e.textContent = etat; });
    pour('.marche', (e) => { e.disabled = !cap.joignable; e.setAttribute('aria-pressed', cap.allume); e.setAttribute('aria-busy', !!this._occupe); });

    racine.querySelector('.choix span').textContent = ambiance.nom;
    racine.querySelector('[data-role="nuancier"]').innerHTML = this._palette().couleurs.map((c) => `<i style="background:rgb(${c.join(',')})"></i>`).join('');

    this._montrerLuminosite();
    pour('[data-reglage="luminosite"]', (e) => { e.disabled = !cap.joignable || (!cap.luminosite && !cap.allume); });
    pour('[data-role="marque-luminosite"]', (e) => { e.textContent = cap.luminosite ? '' : 'à l’écran'; e.hidden = cap.luminosite; });

    pour('.verite', (e) => {
      e.className = 'verite ' + verite.ton;
      e.querySelector('ha-icon').setAttribute('icon', verite.icone);
      e.querySelector('span').textContent = verite.texte;
    });
    if (this._sapinDetail && this._detailOuvert()) this._rafraichirDetail();   // fermée : elle sera rafraîchie à l'ouverture
    this._regler();
  }

  // Pourcentage et curseurs de luminosité seulement (appelé à chaque pas du doigt sur le curseur).
  _montrerLuminosite() {
    const pct = Math.round(this._luminosite() * 100);
    this.shadowRoot.querySelectorAll('[data-role="pct"]').forEach((e) => { e.textContent = pct + ' %'; });
    this.shadowRoot.querySelectorAll('[data-reglage="luminosite"]').forEach((e) => {
      if (this._glisse == null) e.value = pct;
      e.style.setProperty('--pct', pct + '%');
    });
  }

  // Remplace le contenu d'un bloc seulement s'il a changé : les boutons gardent le doigt et le focus posés dessus.
  _poser(element, html) {
    if (element._html !== html) { element._html = html; element.innerHTML = html; }
  }

  _rafraichirDetail() {
    const detail = this.shadowRoot.querySelector('dialog.detail'), cap = this._cap, r = this._reglages;
    const role = (nom) => detail.querySelector(`[data-role="${nom}"]`);
    const marque = (nom, reel, texteReel, texteEcran) => { const e = role(nom); e.textContent = reel ? texteReel : texteEcran; e.classList.toggle('reel', reel); };
    const piloteAmbiance = cap.couleur || cap.blanc || cap.effets.length > 0;
    const govee = this._scenesGovee();

    role('explication').textContent = !cap.existe || !cap.joignable ? ''
      : this._pilote
        ? 'Home Assistant ne peut pas relire l’effet que joue le sapin : la ligne ci-dessus dit ce qui lui a été demandé en dernier, et quand.'
      : !cap.luminosite && !piloteAmbiance
        ? 'Si une mise à jour de Home Assistant apporte la luminosité, les couleurs ou les scènes à cette lampe, la carte s’en servira d’elle-même.'
        : 'Les LED du vrai sapin ne se pilotent pas une à une : le dessin exact des animations n’existe qu’à l’écran.';
    detail.querySelector('.capacites').innerHTML = [['Marche / arrêt', cap.existe], ['Luminosité', cap.luminosite], ['Couleur', cap.couleur],
      ['Blanc réglable', cap.blanc], govee.length ? [govee.length + ' scènes Govee', true]
        : [cap.effets.length ? cap.effets.length + ' scènes' : 'Scènes', cap.effets.length > 0]]
      .map(([nom, oui]) => `<span class="${oui ? 'oui' : ''}"><ha-icon icon="mdi:${oui ? 'check' : 'close'}"></ha-icon>${nom}</span>`).join('');
    const d = this._derniereCommande;
    role('commande').textContent = d ? `Dernière commande envoyée par cette carte (${d.heure}) : ${d.texte}` : 'Aucune commande envoyée par cette carte depuis son affichage.';

    marque('marque-ambiances', piloteAmbiance, this._pilote ? 'vrai sapin : une scène Govee ou une couleur' : 'vrai sapin : une couleur ou une scène', 'à l’écran');
    this._poser(role('tuiles'), AMBIANCES.map((a) => `<button class="tuile" data-ambiance="${a.id}" aria-pressed="${a.id === r.ambiance}">
      ${nuancier((PALETTES[r.palette] || PALETTES[a.palette]).couleurs)}<b>${a.nom}</b><small>${a.detail}</small>
      <small class="reel-court">Vrai sapin : ${echapper(this._court(a))}</small></button>`).join(''));
    // Scènes jouées par le sapin lui-même : celles de l'appli Govee en mode piloté, sinon ses effets locaux.
    const scenes = govee.length ? govee : cap.effets, filtre = normaliser(this._filtre || '');
    role('bloc-scenes').hidden = !scenes.length;
    role('titre-scenes').textContent = govee.length ? `Scènes Govee (${govee.length})` : 'Scènes intégrées au sapin';
    role('texte-scenes').textContent = (govee.length
      ? 'Jouées par le sapin lui-même. Une douzaine passent par le réseau de la maison, les autres par le service en ligne de Govee (Internet nécessaire). '
      : 'Jouées par le sapin lui-même. ') + 'L’écran ne sait pas les imiter : il montre un simple scintillement.';
    detail.querySelector('.filtre').hidden = scenes.length < 20;
    this._poser(role('scenes'), scenes.filter((s) => !filtre || normaliser(s + ' ' + nomScene(s)).includes(filtre))
      .map((s) => `<button class="puce" data-ambiance="scene:${echapper(s)}" aria-pressed="${r.ambiance === 'scene:' + s || (!this._pilote && this._reel().scene === s)}">${echapper(nomScene(s))}</button>`).join(''));

    const vitesse = detail.querySelector('[data-reglage="vitesse"]');
    vitesse.value = Math.round(r.vitesse * 100);
    vitesse.style.setProperty('--pct', ((r.vitesse * 100 - 25) / 275 * 100).toFixed(0) + '%');
    role('vitesse').textContent = '× ' + r.vitesse.toFixed(2).replace('.', ',');
    marque('marque-palette', cap.couleur && !this._pilote, 'écran, et couleur envoyée au vrai sapin', 'à l’écran');
    detail.querySelectorAll('[data-palette]').forEach((e) => e.setAttribute('aria-pressed', e.dataset.palette === r.palette));
    marque('marque-auto', piloteAmbiance, 'envoyé au vrai sapin', 'à l’écran');
    detail.querySelector('.bascule').setAttribute('aria-checked', !!r.auto);
    detail.querySelector('[data-reglage="autoMinutes"]').value = r.autoMinutes;
  }

  _ouvrirMenu() {
    const menu = this.shadowRoot.querySelector('dialog.menu'), bouton = this.shadowRoot.querySelector('.choix');
    menu.innerHTML = `<div role="listbox">${AMBIANCES.map((a) => `<button class="option" role="option" data-ambiance="${a.id}" aria-selected="${a.id === this._reglages.ambiance}">
      ${nuancier((PALETTES[this._reglages.palette] || PALETTES[a.palette]).couleurs)}<span>${a.nom}</span><small>${echapper(this._court(a))}</small></button>`).join('')}</div>`;
    menu.showModal();
    // Placé sous le bouton s'il y a la place, sinon au-dessus ; jamais hors de l'écran.
    const b = bouton.getBoundingClientRect(), marge = 8;
    const largeur = Math.min(Math.max(b.width, 290), window.innerWidth - 2 * marge);
    const hauteur = Math.min(menu.scrollHeight + 2, window.innerHeight - 2 * marge);
    menu.style.width = largeur + 'px';
    menu.style.height = hauteur + 'px';
    menu.style.left = borner(b.right - largeur, marge, window.innerWidth - largeur - marge) + 'px';
    menu.style.top = borner(b.bottom + 4, marge, window.innerHeight - hauteur - marge) + 'px';
  }

  _ouvrirDetail() {
    if (!this._sapinDetail) this._construireDetail();
    this.shadowRoot.querySelector('dialog.detail').showModal();
    this._rafraichir();
  }

  /* ---- gestes de l'utilisateur */

  _surClic(evenement) {
    const dialogue = evenement.target.closest('dialog');
    if (dialogue && evenement.target === dialogue) { dialogue.close(); return; }    // clic sur le fond assombri
    const cible = evenement.target.closest('[data-action], [data-ambiance], [data-palette]');
    if (!cible) return;
    if (cible.dataset.ambiance) {
      this.shadowRoot.querySelector('dialog.menu').close();
      this._choisirAmbiance(cible.dataset.ambiance);
    } else if (cible.dataset.palette) {
      this._reglages.palette = cible.dataset.palette;
      this._enregistrer();
      this._envoyerAmbiance();      // la couleur envoyée au vrai sapin dépend de la palette
      this._rafraichir();
    } else {
      this['_action_' + cible.dataset.action]();
    }
  }

  _action_detail() { if (!this._detailOuvert()) this._ouvrirDetail(); }

  _action_fermer() { this.shadowRoot.querySelector('dialog.detail').close(); }

  _action_menu() { this._ouvrirMenu(); }

  _action_chevron() {
    if (!this._config.navigation_path) { this._ouvrirDetail(); return; }
    history.pushState(null, '', this._config.navigation_path);
    window.dispatchEvent(new CustomEvent('location-changed', { bubbles: true, composed: true, detail: { replace: false } }));
  }

  _action_marche() {
    this._occupe = true;
    this._appeler('light', this._cap.allume ? 'turn_off' : 'turn_on', {});
    this._rafraichir();
  }

  _action_auto() {
    this._reglages.auto = !this._reglages.auto;
    this._enregistrer();
    this._rafraichir();
  }

  _action_hasard() {
    const autres = AMBIANCES.filter((a) => a.id !== this._reglages.ambiance);
    this._choisirAmbiance(autres[Math.floor(Math.random() * autres.length)].id);
  }

  _surSaisie(evenement, relache) {
    const champ = evenement.target, reglage = champ.dataset.reglage;
    if (reglage === 'luminosite') {
      const valeur = Number(champ.value) / 100;
      if (!relache) { this._glisse = valeur; this._montrerLuminosite(); if (!this._image) this._regler(); return; }   // aperçu seulement
      this._glisse = null;
      if (this._cap.luminosite) {
        this._attenteLuminosite = { valeur, fin: performance.now() + 4000 };
        this._appeler('light', 'turn_on', { brightness_pct: Math.round(valeur * 100) });
      } else {
        this._reglages.luminosite = valeur;                                     // réglage d'écran, rien n'est envoyé
        this._enregistrer();
      }
    } else if (reglage === 'filtre') {
      this._filtre = champ.value;
      this._rafraichirDetail();     // seules les puces sont redessinées : le champ garde la main
      return;
    } else if (reglage === 'vitesse') {
      this._reglages.vitesse = Number(champ.value) / 100;
      if (relache) this._enregistrer();
    } else if (reglage === 'autoMinutes') {
      this._reglages.autoMinutes = Number(champ.value);
      this._enregistrer();
      this._arreterMinuteur();
    } else {
      return;
    }
    this._rafraichir();
  }

  /* ---- ambiances et commandes réelles */

  // Change l'ambiance À L'ÉCRAN (avec fondu enchaîné). N'envoie rien.
  _changerAmbiance(id) {
    if (id === this._reglages.ambiance) return;
    this._fondu = { ancienne: this._ambiance(), anciennePalette: this._palette().couleurs, debut: performance.now() };
    this._reglages.ambiance = id;
    this._enregistrer();
  }

  // Choix fait sur la carte (menu, tuile, hasard, mode automatique) : écran + helper + vrai sapin.
  _choisirAmbiance(id) {
    const ambiance = trouverAmbiance(id);
    if (!ambiance) return;
    if (!this._cap.joignable) {
      this._signaler('Sapin injoignable : rien ne lui a été envoyé.');
      this._rafraichir();
      return;
    }
    this._changerAmbiance(id);
    this._reglages.choix = id;
    this._enregistrer();
    if (this._pilote) {
      const scene = id.startsWith('scene:') ? id.slice(6) : null;
      if (scene && !this._scenesGovee().includes(scene)) this._appeler('light', 'turn_on', { effect: scene });   // effet local hors liste
      else this._demander(scene ? SCRIPT_SCENE : SCRIPT_AMBIANCE, scene ? { scene } : { ambiance: ambiance.nom });
    } else {
      this._ecrireAide(ambiance);
      this._envoyerAmbiance();
    }
    this._arreterMinuteur();       // le mode automatique repart pour un intervalle complet
    this._rafraichir();
  }

  _ecrireAide(ambiance) {
    const aide = this._config.mood_entity;
    if (!aide || !this._aide || ambiance.id.startsWith('scene:')) return;
    if (aide.startsWith('input_text.')) {
      this._aideVue = ambiance.nom;
      this._appeler('input_text', 'set_value', { value: ambiance.nom }, aide);
      return;
    }
    const option = (this._aide.attributes.options || []).find((o) => (ambianceDepuisTexte(o) || {}).id === ambiance.id);
    if (!option) { this._erreur = `l’option « ${ambiance.nom} » manque dans ${aide}.`; return; }
    this._aideVue = option;
    this._appeler('input_select', 'select_option', { option }, aide);
  }

  // Envoie au vrai sapin ce que l'ambiance courante prévoit pour lui, et rien d'autre.
  // Confie une demande à un script du sapin et affiche son refus éventuel (service Govee injoignable...).
  _demander(script, donnees) {
    this._erreur = null;
    this._attendreReflet(DELAI_SCRIPT);
    const details = Object.values(donnees).join(', ');
    this._derniereCommande = { heure: new Date().toLocaleTimeString('fr-FR'), texte: `script.${script} · ${details}` };
    this._hass.callService('script', script, donnees, undefined, false, true).then((retour) => {
      const reponse = (retour && retour.response) || {};
      if (reponse.erreur) this._signaler(reponse.erreur);
    }).catch((erreur) => {
      this._signaler(texteErreur(erreur));
    }).finally(() => {     // le script a répondu : ses notes sont écrites, l'écran s'aligne dessus (réussite comme refus)
      this._refletFin = 0;
      clearTimeout(this._refletMinuteur);
      this._aligner();
      this._rafraichir();
    });
  }

  // Affiche un refus sur la ligne du bas ; il s'efface de lui-même.
  _signaler(message) {
    this._erreur = message;
    clearTimeout(this._erreurMinuteur);
    this._erreurMinuteur = setTimeout(() => { this._erreur = null; this._rafraichir(); }, 20000);
  }

  _envoyerAmbiance() {
    if (!this._cap.joignable || this._pilote) return;   // en mode piloté, seuls les scripts parlent au sapin
    const reel = this._reel();
    this._sceneAnnulee = false;
    this._attendreReflet();
    if (reel.type === 'script') this._appeler('script', 'turn_on', {}, reel.script);
    else if (reel.donnees) this._appeler('light', 'turn_on', reel.donnees);
    else if (!this._cap.allume) this._appeler('light', 'turn_on', {});            // choisir une ambiance allume le sapin
  }

  _appeler(domaine, service, donnees, entite = this._config.entity) {
    this._erreur = null;
    const details = Object.entries(donnees).map(([cle, valeur]) => `${cle}: ${Array.isArray(valeur) ? valeur.join(', ') : valeur}`).join(' · ');
    this._derniereCommande = { heure: new Date().toLocaleTimeString('fr-FR'), texte: `${domaine}.${service} → ${entite}${details ? ' · ' + details : ''}` };
    this._hass.callService(domaine, service, donnees, { entity_id: entite }).catch((erreur) => {
      this._signaler(texteErreur(erreur));
      this._occupe = false;
      this._rafraichir();
    });
  }

  /* ---- animation : une seule boucle, arrêtée dès que personne ne regarde */

  // Décide si l'animation et le minuteur du mode automatique doivent tourner, et dessine l'état fixe sinon.
  _regler() {
    if (!this._sapin) return;
    const detail = this._detailOuvert();
    const regardee = this.isConnected && !document.hidden && (this._visible || detail);
    const allume = this._cap.allume;
    const immobile = !!this._mouvement && this._mouvement.matches;      // « réduire les animations » du système
    this._cible = detail ? this._sapinDetail : this._sapin;
    this._pas = 1000 / (detail ? Math.max(IMAGES_DETAIL, this._ips) : this._ips);
    if (regardee && allume && !immobile) {
      if (!this._image) { this._derniere = 0; this._image = requestAnimationFrame(this._tic); }
    } else {
      if (this._image) { cancelAnimationFrame(this._image); this._image = 0; }
      if (allume) this._peindre(performance.now()); else this._cible.eteindre();   // image fixe
    }
    if (regardee && allume && this._reglages.auto) {
      if (!this._minuteur) this._minuteur = setTimeout(() => { this._minuteur = 0; this._ambianceSuivante(); }, Math.max(1, this._reglages.autoMinutes) * 60000);
    } else {
      this._arreterMinuteur();
    }
  }

  _arreterMinuteur() {
    if (this._minuteur) { clearTimeout(this._minuteur); this._minuteur = 0; }
  }

  _ambianceSuivante() {
    const rang = AMBIANCES.findIndex((a) => a.id === this._reglages.ambiance);
    this._choisirAmbiance(AMBIANCES[(rang + 1) % AMBIANCES.length].id);
  }

  // Appelé à chaque rafraîchissement de l'écran ; ne dessine que si l'intervalle voulu est écoulé (plafond d'images).
  _tic(maintenant) {
    this._image = requestAnimationFrame(this._tic);
    const ecoule = maintenant - this._derniere;
    if (ecoule < this._pas - 2) return;
    this._temps += (Math.min(ecoule, 100) / 1000) * this._reglages.vitesse;
    this._derniere = maintenant;
    this._peindre(maintenant);
    this._images++;
  }

  _peindre(maintenant) {
    const fondu = this._fondu, melange = fondu ? (maintenant - fondu.debut) / DUREE_FONDU : 1;
    if (fondu && melange >= 1) this._fondu = null;
    const ambiance = this._ambiance();
    this._cible.peindre({
      ambiance, palette: this._palette(ambiance).couleurs, t: this._temps, intensite: this._luminosite(),
      ancienne: melange < 1 ? fondu.ancienne : null, anciennePalette: melange < 1 ? fondu.anciennePalette : null, melange: lisser(melange),
    });
  }
}

/* ------------------------------------------------------------------------------------- 8. Enregistrement */

if (!customElements.get('sapin-noel-card')) {
  customElements.define('sapin-noel-card', SapinNoelCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: 'sapin-noel-card',
    name: 'Sapin de Noël',
    description: 'Sapin lumineux miniature animé : marche/arrêt, ambiances, luminosité, vue détaillée.',
    preview: true,
  });
}
