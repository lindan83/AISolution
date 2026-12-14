import 'package:flutter/material.dart';

class Builder2PrototypeNavigation extends StatefulWidget {
  const Builder2PrototypeNavigation({
    super.key,
    required this.pages,
    required this.child,
  });

  final Map<String, VoidCallback> pages;
  final Widget child;

  @override
  State<Builder2PrototypeNavigation> createState() =>
      _Builder2PrototypeNavigationState();
}

class _Builder2PrototypeNavigationState
    extends State<Builder2PrototypeNavigation> {
  bool _expanded = false;

  @override
  Widget build(BuildContext context) {
    return Stack(
      fit: StackFit.expand,
      children: [
        widget.child,
        Positioned(
          top: 0,
          right: 0,
          child: SafeArea(
            child: Material(
              elevation: 4,
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  // The app builder places this button above the Navigator.
                  // Keep its accessible name without requiring a route Overlay.
                  Semantics(
                    label: MaterialLocalizations.of(context).showMenuTooltip,
                    child: IconButton(
                      onPressed: () => setState(() => _expanded = !_expanded),
                      icon: const Icon(Icons.route),
                    ),
                  ),
                  if (_expanded)
                    ConstrainedBox(
                      constraints: const BoxConstraints(maxHeight: 360),
                      child: SingleChildScrollView(
                        child: Column(
                          children: [
                            for (final entry in widget.pages.entries)
                              TextButton(
                                onPressed: () {
                                  setState(() => _expanded = false);
                                  entry.value();
                                },
                                child: Text(entry.key),
                              ),
                          ],
                        ),
                      ),
                    ),
                ],
              ),
            ),
          ),
        ),
      ],
    );
  }
}
