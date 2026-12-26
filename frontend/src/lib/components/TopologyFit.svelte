<script lang="ts">
	import { useNodesInitialized, useSvelteFlow } from '@xyflow/svelte';
	import { untrack } from 'svelte';

	/** Fits the view again when `filter` changes, once the new boxes have a size. Only works
	 *  inside <SvelteFlow>, whose own `fitView` does this for the first drawing. */
	let { filter }: { filter: string } = $props();

	const flow = useSvelteFlow();
	const sized = useNodesInitialized();
	let fitted = untrack(() => filter);

	$effect(() => {
		if (filter === fitted || !sized.current) return;
		fitted = filter;
		flow.fitView();
	});
</script>
