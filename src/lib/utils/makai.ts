import type { Issue } from '../apis/makai';

type Branch = {
	entry: Issue['comments'][number];
	depth: number;
	replies: Branch[];
};

// The API keeps deleted numbers and returns comments in posting order.
export function commentThreads(comments: Issue['comments']) {
	const roots: Branch[] = [];
	const seen = new Map<number, Branch>();
	for (const entry of comments) {
		const target = entry.deleted ? 0 : Number(/^>>(\d+)/.exec(entry.body)?.[1]);
		const parent = target > 0 && target < entry.no ? seen.get(target) : undefined;
		const branch = { entry, depth: parent ? parent.depth + 1 : 0, replies: [] };
		(parent?.replies ?? roots).push(branch);
		seen.set(entry.no, branch);
	}

	// Flatten iteratively so long chains need neither recursion nor nested markup.
	const pending = roots.reverse();
	const ordered = [];
	while (pending.length) {
		const { entry, depth, replies } = pending.pop()!;
		ordered.push({ entry, depth });
		for (let i = replies.length - 1; i >= 0; i--) pending.push(replies[i]);
	}
	return ordered;
}
