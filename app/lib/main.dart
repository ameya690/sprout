import 'package:flutter/material.dart';

import 'ui/talk_screen.dart';

void main() => runApp(const SproutApp());

class SproutApp extends StatelessWidget {
  const SproutApp({super.key});

  @override
  Widget build(BuildContext context) => MaterialApp(
    title: 'Sprout',
    debugShowCheckedModeBanner: false,
    theme: ThemeData(
      colorScheme: ColorScheme.fromSeed(seedColor: const Color(0xFF5FA85F)),
      useMaterial3: true,
    ),
    home: const TalkScreen(),
  );
}
