# Shared components

Reusable template pieces. Colour and presentation live in the `sbl-*` classes in `theme/static_src/src/styles.css`;
page templates never carry colours.

## Empty state

`feedback/empty_state.html` is the site's one empty state: icon, title, message, a primary and an optional secondary
action. Pass resolved URLs (`{% url … as x %}` first), and keep the include on one line (a tag must not wrap).

```django
{% url 'trips:trip_create' as create_url %}
{% include 'components/feedback/empty_state.html' with icon="bi-map" title="No trips yet" message="Start one from scratch." action_url=create_url action_text="Start a trip" %}
```

See the comment at the top of the template for every parameter (`card=False` drops the card frame).
