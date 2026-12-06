/**
 * Tipos del dominio. Son espejo de los schemas Pydantic del backend
 * (`backend/app/llm/schemas.py` y `backend/app/api/v1/analyses.py`).
 * Si el backend cambia un campo, actualizar este archivo y verificar
 * el AC del PR.
 */

export type EnergyLevel = 'low' | 'medium' | 'high';
export type MatchMode = 'complete' | 'retrieved';

export interface MatchAnalysis {
	score: number;
	strengths: string[];
	gaps: string[];
	energy_level: EnergyLevel;
	reasoning: string;
	mode?: MatchMode;
	chunks_used?: number | null;
}

export interface AnalysisSummary {
	id: number;
	profile_id: number | null;
	job_description_id: number;
	score: number | null;
	created_at: string;
}

export interface JobDescriptionEmbedded {
	id: number;
	title: string | null;
	company: string | null;
	snippet: string;
}

export interface AnalysisDetail {
	id: number;
	profile_id: number | null;
	job_description_id: number;
	score: number | null;
	strengths: string[];
	gaps: string[];
	energy_level: string | null;
	reasoning: string | null;
	created_at: string;
	job_description: JobDescriptionEmbedded;
}

export interface Profile {
	id: number;
	title?: string | null;
}

export interface MatchRequest {
	jd_text: string;
	profile_id: number;
}

export interface PaginatedAnalyses<T> {
	items: T[];
	limit: number;
	offset: number;
	total: number;
}

// === Sprint 2: accounts, CVs, recruiter, billing, audit ===

export type Role = 'job_seeker' | 'recruiter';

export interface TokenResponse {
	access_token: string;
	refresh_token: string;
	token_type: string;
}

export interface SignUpPayload {
	email: string;
	password: string;
	role: Role;
	full_name: string;
	locale: string;
	accept_tos: boolean;
	good_faith_declaration: boolean;
	tos_version: string;
}

export interface SessionUser {
	id: number;
	email: string;
	role: Role;
	full_name: string;
	locale: string;
	email_verified_at?: string | null;
}

export interface CVStructuredData {
	full_name: string;
	email?: string | null;
	phone?: string | null;
	location?: string | null;
	// PERFIL PROFESIONAL: el párrafo bajo la línea de contacto.
	summary?: string | null;
	experience: Record<string, unknown>[];
	education: Record<string, unknown>[];
	skills: string[];
	// The backend contract is a list of language NAMES (the extractor and
	// `AdaptedCV.languages` both use `list[str]`). Legacy rows stored one
	// dict per language, so both shapes are accepted.
	languages?: (string | Record<string, unknown>)[];
	// Enlaces de contacto (GitHub, portafolio, LinkedIn): {label, url}.
	links?: Record<string, unknown>[];
}

export interface CVSummary {
	id: number;
	original_filename: string;
	detected_locale: string | null;
	created_at: string;
	last_edited_at: string;
}

// === CV-completion chat (pre-adaptation interview) ===

export interface ChatMessage {
	role: 'agent' | 'user';
	text: string;
}

export interface CvChatPatch {
	email?: string | null;
	phone?: string | null;
	location?: string | null;
	summary?: string | null;
	skills_add?: string[];
	experience_notes?: { entry: string; bullet: string }[];
	languages_add?: { name: string; level: string }[];
	// Requisitos de la vacante que el usuario confirmó NO tener: el agente
	// no vuelve a preguntarlos y el cierre los lista como brechas.
	gaps_confirmed?: string[];
}

export interface CvChatNextResponse {
	reply: string;
	question: string;
	done: boolean;
	/** Datos extraídos de la ÚLTIMA respuesta del usuario (parche acumulable). */
	extracted: CvChatPatch;
}

export interface CvChatApplyResponse {
	structured: CVStructuredData;
	applied: number;
	skipped: number;
}

export interface CVDetail extends CVSummary {
	structured: Record<string, unknown>;
	raw_text: string | null;
}

export interface CVUploadResult {
	cv_id: number;
	original_filename: string;
	detected_locale: string;
	structured: Record<string, unknown>;
}

export interface Candidate {
	id: number;
	recruiter_id: number;
	full_name: string;
	email: string | null;
	phone: string | null;
	notes: string | null;
	cv_id: number | null;
	last_analysed_at: string | null;
	created_at: string;
}

export interface CandidateListResponse {
	items: Candidate[];
	total: number;
	page: number;
	page_size: number;
	has_more: boolean;
}

export interface CandidateMatchResult {
	candidate_id: number;
	score: number | null;
	reasoning: string | null;
	created_at: string;
}

export interface RankedCandidates {
	items: Candidate[];
	total: number;
	effective_scores: Record<string, number>;
	total_candidates: number;
	is_truncated: boolean;
}

export interface ConsentState {
	accepted_at: string;
	tos_version: string;
}

export interface Plan {
	plan_id: string;
	name: string;
	tier: string;
	/** Precio en pesos colombianos (0 = plan gratuito). Es el precio que
	 *  cobra Wompi y el que se muestra mientras la moneda del plan sea COP. */
	price_cop?: number;
	/** Precio en centavos de dólar (9 USD = 900). Vive en el catálogo para
	 *  cuando el producto pase a una pasarela que cobre en dólares. */
	price_cents?: number;
	/** La moneda que se cobra y se muestra: "cop" o "usd". Dice cuál de los
	 *  dos precios de arriba es el vivo. */
	currency: string;
	interval: string;
	features: string[];
	limits: Record<string, unknown>;
}

export interface SubscriptionInfo {
	plan_id: string;
	status: string;
	current_period_end: string | null;
	limits: Record<string, unknown>;
	usage: Record<string, unknown>;
	overage: number;
	/** Stripe customer id from the active subscription; null for free-tier users. */
	stripe_customer_id?: string | null;
	/** True when the user has an active Stripe subscription we can open the portal for. */
	has_portal_access: boolean;
}

export interface AuditIssue {
	seccion: string;
	problema: string;
	severidad: string;
}

export interface AuditAnonymousResult {
	audit_token: string;
	mode?: 'cv_only' | 'jd_directed';
	score: number;
	strengths: string[];
	gaps: string[];
	energy_level: string;
	reasoning: string;
	problematicas?: AuditIssue[];
	recomendaciones?: string[];
}

// === Sprint 3: CV -> JD Adaptation (Slice A) ===

export interface AdaptedExperienceItem {
	title: string;
	company: string;
	dates: string;
	description: string;
}

export interface AdaptedCV {
	full_name: string;
	// Identidad copiada textualmente del CV fuente por el runner (no la
	// emite el modelo). Filas adaptadas antes de esa fusión no la traen:
	// por eso todos los campos son opcionales.
	email?: string | null;
	phone?: string | null;
	location?: string | null;
	summary?: string | null;
	experience: AdaptedExperienceItem[];
	skills: string[];
	education?: Record<string, unknown>[];
	languages?: string[];
	programs?: AdaptedExperienceItem[];
}

export interface AdaptationRequest {
	cv_id: number;
	jd_text: string;
}

export interface AdaptationSummary {
	id: number;
	cv_id: number;
	jd_text_hash: string;
	status: 'pending' | 'completed' | 'failed';
	error_code: string | null;
	created_at: string;
	completed_at: string | null;
}

export interface AdaptationDetail extends AdaptationSummary {
	adapted_cv: AdaptedCV | null;
	error_message: string | null;
}

export class ApiError extends Error {
	readonly status: number;
	readonly cause?: string;
	readonly code?: string;
	readonly retryAfter?: number;

	constructor(message: string, status: number, cause?: string, code?: string, retryAfter?: number) {
		super(message);
		this.name = 'ApiError';
		this.status = status;
		this.cause = cause;
		this.code = code;
		this.retryAfter = retryAfter;
	}
}

// === Job Offers ===

export interface JobOffer {
	id: number;
	title: string;
	company: string;
	url: string | null;
	snippet: string;
	published_date: string | null;
	score: number | null;
	status: string;
	created_at: string;
}

export type EmailFrequency = 'none' | 'daily' | 'weekly';

export interface OfferPreferences {
	frequency_hours: number;
	top_n: number;
	email_frequency: EmailFrequency;
	remote_only?: boolean | null;
	location?: string | null;
	salary_min?: number | null;
}