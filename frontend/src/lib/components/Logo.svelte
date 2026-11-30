<script lang="ts">
	/**
	 * Marca de eptus: "la pieza que encaja".
	 *
	 * Un marco (cuadrado con una esquina abierta en cuarto de circulo) y la
	 * pieza —un circulo mas chico que el hueco— todavia por colocar. Es la
	 * metafora del producto: tu perfil por encajar en la vacante.
	 *
	 * Dos tonos a proposito: el marco usa `currentColor` (la tinta del tema) y
	 * la pieza el color de marca. La marca es decorativa —el nombre va en el
	 * texto que la acompaña— asi que se oculta a los lectores de pantalla.
	 */
	export let size = 26;

	/**
	 * Animacion de marca: el marco se dibuja y la pieza entra a encajar.
	 *
	 * Es opt-in a proposito. En el header (26 px) el dibujado es ruido: la
	 * marca se anima una vez, grande, en el hero de la portada, que es donde
	 * la marca tiene que contar algo ("la pieza que encaja") en vez de
	 * repetir su nombre.
	 *
	 * Reglas de marca que esta animacion respeta:
	 * - la pieza NUNCA queda del tamaño del hueco (eso seria otra marca):
	 *   se acerca, se asienta y para, siempre con su radio de 5.2;
	 * - nunca se estira ni se rota el trazo: solo se dibuja.
	 */
	export let animated = false;
</script>

<svg
	class="logo"
	class:logo--animated={animated}
	width={size}
	height={size}
	viewBox="0 0 32 32"
	fill="none"
	stroke="currentColor"
	stroke-width="3.6"
	aria-hidden="true"
	focusable="false"
>
	<!-- Marco con la esquina superior derecha abierta (cuarto de circulo concavo). -->
	<path class="logo__frame" d="M21.5 3.5 H3.5 V28.5 H28.5 V10.5 A7 7 0 0 0 21.5 3.5 Z" />
	<!-- La pieza: todavia sin encajar. -->
	<circle class="logo__piece" cx="21.5" cy="10.5" r="5.2" fill="var(--color-action)" stroke="none" />
	<!-- El pulso: una sola onda cuando la pieza se asienta. Decorativa. -->
	{#if animated}
		<circle
			class="logo__pulse"
			cx="21.5"
			cy="10.5"
			r="5.2"
			fill="none"
			stroke="var(--color-action)"
			stroke-width="2"
		/>
	{/if}
</svg>

<style>
	.logo {
		display: block;
		flex: none;
	}

	/* Las duraciones salen de los tokens de movimiento, asi que el bloque de
	   `prefers-reduced-motion` (que los colapsa a 0.01ms) apaga esta animacion
	   sin necesidad de una regla aparte: la marca aparece ya encajada.

	   El compás del hero es lento: el marco se dibuja en el primer segundo,
	   la pieza entra a encajar y se asienta hacia el segundo 2 y el pulso se
	   apaga en el 2,6 s. La marca completa y su nombre terminan de asentarse
	   a los 3 s. */
	.logo--animated .logo__frame {
		stroke-dasharray: 120;
		stroke-dashoffset: 120;
		animation: logo-draw calc(var(--duration-slow) * 3.5) var(--ease-out) forwards;
	}

	/* La pieza entra desde abajo a la izquierda —dentro del marco, sin salirse
	   del recuadro— y se asienta en el hueco con el rebote del easing de
	   resorte. El "backwards" la deja en su sitio de partida durante la
	   espera, para que no aparezca de golpe ya encajada. */
	.logo--animated .logo__piece {
		animation: logo-fit calc(var(--duration-slow) * 3.5) var(--ease-spring)
			calc(var(--duration-slow) * 2.35) backwards;
	}

	.logo--animated .logo__pulse {
		opacity: 0;
		transform-box: fill-box;
		transform-origin: center;
		animation: logo-pulse calc(var(--duration-slow) * 2) var(--ease-out)
			calc(var(--duration-slow) * 5.6) forwards;
	}

	@keyframes logo-draw {
		to {
			stroke-dashoffset: 0;
		}
	}

	@keyframes logo-fit {
		from {
			transform: translate(-7px, 7px);
		}
		to {
			transform: translate(0, 0);
		}
	}

	@keyframes logo-pulse {
		0% {
			opacity: 0.5;
			transform: scale(1);
		}
		100% {
			opacity: 0;
			transform: scale(2.2);
		}
	}
</style>
