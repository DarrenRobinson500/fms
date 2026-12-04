"""VDA 5050 orders for missions. The bridge adds the header and checks each against its schema.

Until traffic management (S6) every node and edge is released: there are no reservations yet to bound the
release by (rule 4 applies from S6, when only the reserved path ahead is released and the rest is horizon).
Node ids are the route graph's node keys; each edge's maxSpeed is the map's for that edge."""
PICK, DROP = 'pick', 'drop'


def action(kind, action_id, blocking='HARD', **params):
    return {'actionType': kind, 'actionId': action_id, 'blockingType': blocking,
            'actionParameters': [{'key': k, 'value': v} for k, v in sorted(params.items())]}


def order(routes, path, order_id, actions_at=None):
    """path: node keys, the robot's own node first. actions_at: {index in path: [actions]}."""
    actions_at = actions_at or {}
    map_id = routes.version.vda_map_id
    nodes = []
    for i, key in enumerate(path):
        x, y = routes.positions[key]
        nodes.append({'nodeId': key, 'sequenceId': 2 * i, 'released': True,
                      'nodePosition': {'x': x, 'y': y, 'mapId': map_id}, 'actions': actions_at.get(i, [])})
    edges = []
    for i, (a, b) in enumerate(zip(path, path[1:])):
        edges.append({'edgeId': f'{a}-{b}', 'sequenceId': 2 * i + 1, 'released': True, 'startNodeId': a,
                      'endNodeId': b, 'maxSpeed': routes.edges[(a, b)]['max_speed'], 'actions': []})
    return {'orderId': order_id, 'orderUpdateId': 0, 'nodes': nodes, 'edges': edges}


def instant(*actions):
    return {'actions': list(actions)}


def pick_id(mission):
    return f'm{mission.pk}-{PICK}'


def drop_id(mission):
    return f'm{mission.pk}-{DROP}'
