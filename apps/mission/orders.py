"""VDA 5050 actions for missions. Orders themselves are built by traffic (apps.traffic.manager), which releases
only the reserved part of a route (rule 4); the bridge adds the header and checks each against its schema."""
PICK, DROP = 'pick', 'drop'


def action(kind, action_id, blocking='HARD', **params):
    return {'actionType': kind, 'actionId': action_id, 'blockingType': blocking,
            'actionParameters': [{'key': k, 'value': v} for k, v in sorted(params.items())]}


def instant(*actions):
    return {'actions': list(actions)}


def pick_id(mission):
    return f'm{mission.pk}-{PICK}'


def drop_id(mission):
    return f'm{mission.pk}-{DROP}'
