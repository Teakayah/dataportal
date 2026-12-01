import type { Locale } from "./types";

const MESSAGES: Record<Locale, Record<string, string>> = {
  en: {
    "app.title": "Data Portal",
    "app.badge": "Home",
    "app.companion": "Data Dictionary",
    "app.dictionary_unavailable": "The Data Dictionary catalog is unavailable for this view.",
    "app.tagline": "Your single front door to business reports and trusted data.",
    "nav.overview": "Home",
    "nav.workspaces": "Dashboards",
    "nav.search": "Search",
    "nav.assistant": "Guided Helper",
    "nav.dictionary": "Data Dictionary",
    "nav.admin": "Stewardship",
    "auth.eyebrow": "§ Enterprise Reporting & Data Portal",
    "auth.headline": "Your single front door to business reports and trusted data.",
    "auth.subcopy":
      "Open your team's live Power BI dashboards, verify what every metric means in the Business Data Dictionary, and find the right numbers for your decisions — automatically tailored to your department.",
    "auth.sign_in_entra": "Sign in with Single Sign-On",
    "auth.dev_personas": "Quick preview by department role",
    "auth.sign_out": "Sign out",
    "overview.eyebrow": "§ Enterprise Data Portal",
    "overview.headline": "Find the right report or metric definition.",
    "overview.lead":
      "Welcome to Data Portal — your central hub connecting live Power BI dashboards with plain-language metric definitions from the Data Dictionary, personalized for your role.",
    "overview.shelf_title": "My reference shelf",
    "overview.recent_title": "Recently opened",
    "overview.featured_title": "Featured dashboards",
    "overview.announcements_title": "What's new & updates",
    "overview.open_dictionary": "Open Data Dictionary",
    "overview.open_assistant": "Not sure where to look? Ask the Guided Helper",
    "overview.tables_granted": "verified datasets",
    "shelf.empty": "Pin any Power BI dashboard or dataset definition to keep it on your desk.",
    "shelf.open": "Open",
    "shelf.remove": "Remove {item} from shelf",
    "shelf.pin": "Pin {item}",
    "shelf.unpin": "Unpin {item}",
    "shelf.definitions_title": "Business definitions for {department}",
    "shelf.definitions_help": "Click any dataset to read its plain-language definition and column guide.",
    "shelf.asset.workspace": "Workspace",
    "shelf.asset.dashboard": "Dashboard",
    "shelf.asset.table": "Dataset",
    "shelf.toast_pinned": "Pinned to your reference shelf.",
    "shelf.toast_removed": "Removed from shelf.",
    "shelf.toast_error": "Could not update shelf.",
    "shelf.department.finance": "Finance",
    "shelf.department.research": "Research",
    "shelf.department.hr": "HR",
    "shelf.department.it": "IT",
    "shelf.department.sales": "Sales",
    "shelf.department.executive": "Executive",
    "shelf.department.data_stewardship": "Data Stewardship",
    "shelf.department.general": "General",
    "pillar.section_eyebrow": "§ How Data Portal works",
    "pillar.section_title": "Everything you need to work with data confidently",
    "pillar.1.title": "Live Dashboards & Scorecards",
    "pillar.1.desc":
      "Launch official Power BI reports for your department in one click. Every workspace shows only what is relevant to your role, with clear refresh schedules and owners.",
    "pillar.1.cta": "Explore dashboards",
    "pillar.2.title": "Business Data Dictionary",
    "pillar.2.desc":
      "Understand the exact meaning, calculation rules, and quality score behind every metric and column before presenting numbers in a meeting.",
    "pillar.2.cta": "Browse definitions",
    "pillar.3.title": "Guided Discovery & Access",
    "pillar.3.desc":
      "Looking for a specific KPI or need access to another team's workspace? Ask our guided helper in plain language or request access directly from the steward.",
    "pillar.3.cta": "Ask the Guided Helper",
    "search.placeholder":
      "Search dashboards, workspaces, datasets, or metrics (e.g. Grant Awards)...",
    "search.submit": "Search",
    "search.all": "All resources",
    "search.pbi_only": "Dashboards",
    "search.tables_only": "Data Dictionary",
    "search.empty_title": "No matching resources.",
    "search.empty_body":
      "Try a shorter term, include additional workspaces to request access, or ask the Guided Helper.",
    "workspaces.title": "Dashboards & workspaces",
    "workspaces.show_discoverable": "Include other teams' workspaces to request access",
    "workspaces.granted": "Available",
    "workspaces.restricted": "Request required",
    "workspaces.open_pbi": "Open in Power BI",
    "workspaces.inspect_lineage": "View definition",
    "workspaces.request_access": "Request access",
    "workspaces.pin": "Pin",
    "workspaces.pinned": "Pinned",
    "assistant.eyebrow": "§ Guided support",
    "assistant.title": "Where do I find X?",
    "assistant.subtitle":
      "Select what you need and describe your question in plain language. We match you to the right Power BI dashboard, verified dataset definition, or data steward.",
    "assistant.step_intent": "1. What are you looking for?",
    "assistant.step_domain": "2. Business area (optional)",
    "assistant.step_question": "3. Describe your metric, report, or question",
    "assistant.ask_button": "Find matching resources",
    "assistant.results_title": "Recommended path",
    "admin.insights_tab": "Utilization insights",
    "admin.catalog_tab": "Catalog & access manager",
    "admin.requests_tab": "Access requests",
    "admin.sync_tab": "Sync & export",
    "a11y.skip_to_main": "Skip to main content",
    "a11y.primary_nav": "Primary navigation",
    "a11y.opens_new_tab": "opens in a new tab",
    "a11y.search_overview_label": "Search dashboards, workspaces, datasets, or metrics",
    "a11y.search_scope": "Filter search results by resource type",
    "a11y.filter_by_domain": "Filter by business area",
    "a11y.loading_portal": "Loading Data Portal...",
    "a11y.reference_shelf": "Reference shelf and quick links",
    "a11y.recommended_path": "Recommended resources",
    "a11y.intent_group": "Resource intent",
    "a11y.domain_group": "Business area filter",
    "a11y.catalog_tabs": "Catalog management sections",
    "a11y.role_preview": "Role view preview",
    "a11y.search_results_none": "No matching resources found.",
    "a11y.searching": "Searching resources...",
  },
  fr: {
    "app.title": "Data Portal",
    "app.badge": "Accueil",
    "app.companion": "Data Dictionary",
    "app.dictionary_unavailable": "Le catalogue du dictionnaire de données est indisponible pour cette vue.",
    "app.tagline": "Votre porte d'entrée unique vers vos rapports et données de confiance.",
    "nav.overview": "Accueil",
    "nav.workspaces": "Tableaux de bord",
    "nav.search": "Recherche",
    "nav.assistant": "Guide",
    "nav.dictionary": "Dictionnaire",
    "nav.admin": "Gouvernance",
    "auth.eyebrow": "§ Portail de rapports et de données",
    "auth.headline": "Votre porte d'entrée unique vers vos rapports et données de confiance.",
    "auth.subcopy":
      "Ouvrez les tableaux de bord Power BI de votre équipe, vérifiez le sens de chaque indicateur dans le Dictionnaire de données et trouvez les bons chiffres — personnalisé selon votre département.",
    "auth.sign_in_entra": "Connexion unique (SSO)",
    "auth.dev_personas": "Aperçu rapide par rôle métier",
    "auth.sign_out": "Déconnexion",
    "overview.eyebrow": "§ Portail de données d'entreprise",
    "overview.headline": "Trouvez le bon rapport ou la bonne définition.",
    "overview.lead":
      "Bienvenue sur Data Portal — votre espace central reliant les tableaux de bord Power BI aux définitions métier du Dictionnaire de données, personnalisé selon votre rôle.",
    "overview.shelf_title": "Mon étagère de référence",
    "overview.recent_title": "Ouverts récemment",
    "overview.featured_title": "Tableaux de bord en vedette",
    "overview.announcements_title": "Nouveautés et avis",
    "overview.open_dictionary": "Ouvrir Data Dictionary",
    "overview.open_assistant": "Besoin d'aide ? Ouvrir le guide",
    "overview.tables_granted": "jeux de données vérifiés",
    "shelf.empty": "Épinglez vos tableaux de bord Power BI et vos définitions de jeux de données pour les retrouver ici.",
    "shelf.open": "Ouvrir",
    "shelf.remove": "Retirer {item} de l’étagère",
    "shelf.pin": "Épingler {item}",
    "shelf.unpin": "Désépingler {item}",
    "shelf.definitions_title": "Définitions métier · {department}",
    "shelf.definitions_help": "Sélectionnez un jeu de données pour consulter sa définition et le guide de ses colonnes.",
    "shelf.asset.workspace": "Espace de travail",
    "shelf.asset.dashboard": "Tableau de bord",
    "shelf.asset.table": "Jeu de données",
    "shelf.toast_pinned": "Épinglé à votre étagère de référence.",
    "shelf.toast_removed": "Retiré de votre étagère.",
    "shelf.toast_error": "Impossible de mettre à jour votre étagère.",
    "shelf.department.finance": "Finance",
    "shelf.department.research": "Recherche",
    "shelf.department.hr": "Ressources humaines",
    "shelf.department.it": "Technologies de l’information",
    "shelf.department.sales": "Ventes",
    "shelf.department.executive": "Direction",
    "shelf.department.data_stewardship": "Gouvernance des données",
    "shelf.department.general": "Général",
    "pillar.section_eyebrow": "§ Comment fonctionne Data Portal",
    "pillar.section_title": "Tout pour travailler avec vos données en toute confiance",
    "pillar.1.title": "Tableaux de bord en direct",
    "pillar.1.desc":
      "Ouvrez les rapports Power BI officiels de votre département en un clic, déjà filtrés selon votre rôle avec la fréquence de mise à jour.",
    "pillar.1.cta": "Explorer les rapports",
    "pillar.2.title": "Dictionnaire de données métier",
    "pillar.2.desc":
      "Comprenez la définition exacte, les règles de calcul et la qualité de chaque indicateur avant de partager vos chiffres.",
    "pillar.2.cta": "Parcourir les définitions",
    "pillar.3.title": "Orientation guidée et accès",
    "pillar.3.desc":
      "Vous cherchez un indicateur précis ou souhaitez accéder à un autre espace ? Posez votre question en langage courant ou demandez l'accès.",
    "pillar.3.cta": "Utiliser le guide",
    "search.placeholder":
      "Rechercher un tableau de bord, un espace ou un indicateur (ex. Grant Awards)...",
    "search.submit": "Rechercher",
    "search.all": "Toutes les ressources",
    "search.pbi_only": "Tableaux de bord",
    "search.tables_only": "Dictionnaire",
    "search.empty_title": "Aucune ressource correspondante.",
    "search.empty_body":
      "Essayez un terme plus court, incluez d'autres espaces pour demander l'accès ou utilisez le guide.",
    "workspaces.title": "Espaces et tableaux de bord",
    "workspaces.show_discoverable":
      "Inclure les espaces des autres équipes pour demander l'accès",
    "workspaces.granted": "Disponible",
    "workspaces.restricted": "Accès sur demande",
    "workspaces.open_pbi": "Ouvrir dans Power BI",
    "workspaces.inspect_lineage": "Voir la définition",
    "workspaces.request_access": "Demander l'accès",
    "workspaces.pin": "Épingler",
    "workspaces.pinned": "Épinglé",
    "assistant.eyebrow": "§ Soutien guidé",
    "assistant.title": "Où trouver une information ?",
    "assistant.subtitle":
      "Choisissez votre besoin et décrivez votre question en langage courant. Nous vous orientons vers le bon tableau de bord Power BI, le jeu de données vérifié ou le responsable.",
    "assistant.step_intent": "1. Que cherchez-vous ?",
    "assistant.step_domain": "2. Domaine métier (facultatif)",
    "assistant.step_question": "3. Décrivez votre indicateur, rapport ou question",
    "assistant.ask_button": "Trouver les ressources",
    "assistant.results_title": "Parcours recommandé",
    "admin.insights_tab": "Analyse d'utilisation",
    "admin.catalog_tab": "Catalogue et accès",
    "admin.requests_tab": "Demandes d'accès",
    "admin.sync_tab": "Synchro et export",
    "a11y.skip_to_main": "Aller au contenu principal",
    "a11y.primary_nav": "Navigation principale",
    "a11y.opens_new_tab": "s'ouvre dans un nouvel onglet",
    "a11y.search_overview_label": "Rechercher un tableau de bord, un espace, un jeu de données ou un indicateur",
    "a11y.search_scope": "Filtrer les résultats par type de ressource",
    "a11y.filter_by_domain": "Filtrer par domaine métier",
    "a11y.loading_portal": "Chargement de Data Portal...",
    "a11y.reference_shelf": "Étagère de référence et accès rapides",
    "a11y.recommended_path": "Ressources recommandées",
    "a11y.intent_group": "Type de besoin",
    "a11y.domain_group": "Filtre par domaine métier",
    "a11y.catalog_tabs": "Sections de gestion du catalogue",
    "a11y.role_preview": "Aperçu selon le rôle",
    "a11y.search_results_none": "Aucune ressource correspondante trouvée.",
    "a11y.searching": "Recherche en cours...",
  },
};

const GROUP_LABELS: Record<string, string> = {
  SELECT_ALL_USERS: "All Employees",
  all_employees: "All Employees",
  finance_group: "Finance",
  hr_group: "People & Culture",
  research_group: "Research",
  it_group: "Technology",
  admin_group: "Data Stewardship",
  mock_admin_group: "Demo Admin",
};

/**
 * Formats an internal Entra security group identifier into a human-readable
 * department or role label.
 *
 * @param group - Raw Entra group slug or identifier (e.g., `"finance_group"`).
 * @returns Friendly display label for UI badges and access summaries.
 */
export function formatGroupName(group: string): string {
  const mapped = GROUP_LABELS[group];
  if (mapped) return mapped;
  return group
    .replace(/_group$/i, "")
    .replace(/_/g, " ")
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

/**
 * Formats a list of Entra security groups into a deduplicated, comma-separated
 * summary string of friendly department labels.
 *
 * @param groups - Array of raw Entra security group identifiers.
 * @returns Comma-separated list of unique human-readable group labels.
 */
export function formatGroupList(groups: string[]): string {
  const seen = new Set<string>();
  const labels: string[] = [];
  for (const g of groups) {
    const label = formatGroupName(g);
    if (!seen.has(label)) {
      seen.add(label);
      labels.push(label);
    }
  }
  return labels.join(", ");
}

/**
 * Converts a three-part Unity Catalog table name (e.g., `"research_org.finance.grant_awards"`)
 * into a readable business title with recognized acronyms uppercased.
 *
 * @param fullName - Fully qualified Unity Catalog table identifier (`catalog.schema.table`).
 * @returns Human-readable title string for display in pills and dialogs.
 */
export function formatTableTitle(fullName: string): string {
  const parts = fullName.split(".");
  const raw = parts[parts.length - 1] || fullName;
  const ACRONYMS = new Set(["kpi", "ltv", "gl", "fct", "dim", "okrs", "okr", "hr", "it"]);
  return raw
    .split("_")
    .filter((w) => w.length > 0)
    .map((word) => {
      const lower = word.toLowerCase();
      if (lower === "fct") return "Fact";
      if (lower === "dim") return "Dimension";
      if (ACRONYMS.has(lower)) return lower.toUpperCase();
      return lower.charAt(0).toUpperCase() + lower.slice(1);
    })
    .join(" ");
}

/**
 * Looks up a localized UI message for the given locale, falling back to English
 * and finally the raw key if no translation is registered.
 *
 * @param locale - Active UI locale (`"en"` or `"fr"`).
 * @param key - Dot-delimited translation key (e.g., `"nav.overview"`).
 * @param values - Optional substitutions for named placeholders.
 * @returns Localized message string.
 */
export function t(locale: Locale, key: string, values?: Record<string, string>): string {
  const message = MESSAGES[locale]?.[key] || MESSAGES.en[key] || key;
  return values ? message.replace(/\{(\w+)\}/g, (placeholder, name) => values[name] ?? placeholder) : message;
}

/** Localize the built-in department labels used on the Reference Shelf. */
export function formatShelfDepartment(locale: Locale, department: string): string {
  const slug = department.toLowerCase().replace(/ +/g, "_");
  return MESSAGES[locale][`shelf.department.${slug}`] || department;
}
