import 'package:flutter/material.dart';

const _faces = [
  Icons.sentiment_very_dissatisfied_rounded,
  Icons.sentiment_dissatisfied_rounded,
  Icons.sentiment_neutral_rounded,
  Icons.sentiment_satisfied_rounded,
  Icons.sentiment_very_satisfied_rounded,
];

/// Post-session question for testers: "How natural did Sprout feel?" (1-5).
///
/// Deliberately says nothing about mouth-sync: testers don't know which arm
/// (tuned or baseline) their session was in. See docs/NATURALNESS.md.
Future<int?> showRatingSheet(BuildContext context) => showModalBottomSheet<int>(
  context: context,
  showDragHandle: true,
  builder: (context) => SafeArea(
    child: Padding(
      padding: const EdgeInsets.fromLTRB(24, 0, 24, 24),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Text('How natural did Sprout feel?', style: Theme.of(context).textTheme.titleLarge),
          const SizedBox(height: 4),
          const Text('Like talking with a character, not a machine.'),
          const SizedBox(height: 20),
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceEvenly,
            children: [
              for (var i = 0; i < _faces.length; i++)
                IconButton(
                  key: ValueKey('rating-${i + 1}'),
                  iconSize: 44,
                  tooltip: '${i + 1} of 5',
                  icon: Icon(_faces[i]),
                  onPressed: () => Navigator.of(context).pop(i + 1),
                ),
            ],
          ),
        ],
      ),
    ),
  ),
);
