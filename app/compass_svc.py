import json
import logging
import uuid

from aiohttp import web

from app.service.auth_svc import for_all_public_methods, check_authorization


class LayerError(ValueError):
    """The layer cannot be used, or none can be made. The text is the reason in the answer."""


@for_all_public_methods(check_authorization)
class CompassService:
    """The routes of the Compass page: a layer for the ATT&CK Navigator from abilities, and an adversary from a layer file. The decorator checks the login."""

    def __init__(self, services):
        """Keep the services that the routes need.

        :param services: services of Caldera by name; auth_svc, data_svc and rest_svc are used
        """
        self.services = services
        self.auth_svc = self.services.get('auth_svc')
        self.data_svc = self.services.get('data_svc')
        self.rest_svc = self.services.get('rest_svc')
        self.log = logging.getLogger('compass_svc')

    @staticmethod
    def _get_layer_boilerplate(name, description):
        return dict(
            version='3.0',
            name=name,
            description=description,
            domain='mitre-enterprise',
            techniques=[],
            legendItems=[],
            showTacticRowBackground=True,
            tacticRowBackground='#205b8f',
            selectTechniquesAcrossTactics=True,
            selectSubtechniquesWithParent=True,
            gradient=dict(
                colors=[
                    '#ffffff',
                    '#66ff66'
                ],
                minValue=0,
                maxValue=1
            )
        )

    async def _get_access(self, request):
        """Return the access of the caller of a request, as a condition for locate(): access with all permissions of this user."""
        return dict(access=tuple(await self.auth_svc.get_permissions(request)))

    async def _get_all_abilities(self):
        return 'All-Abilities', 'full set of techniques available', [ability.display for ability in await self.services.get('data_svc').locate('abilities')]

    async def _get_adversary_abilities(self, request_body, access):
        """Return what a layer shows of one adversary.

        :param request_body: JSON of the request, with the adversary_id
        :param access: condition with the access of the caller, see _get_access
        :return: name, description and abilities of the adversary
        :raises LayerError: if the caller has no such adversary
        """
        adversaries = await self.rest_svc.display_objects(object_name='adversaries', data=dict(adversary_id=request_body.get('adversary_id'), **access))
        if not adversaries:
            raise LayerError('There is no adversary with this adversary_id.')
        adversary = adversaries[0]
        return adversary['name'], adversary['description'], adversary['atomic_ordering']

    async def generate_layer(self, request):
        """Answer with a layer for the ATT&CK Navigator that marks the techniques of an adversary or of all abilities.

        :param request: its JSON has the index, adversary or all, and for an adversary the adversary_id
        :return: JSON of the layer, or an error with status 400 if the request does not say what to show
        """
        ability_functions = dict(
            adversary=self._get_adversary_abilities,
            all=lambda _, access: self._get_all_abilities()  # for both teams, a layer names only techniques
        )
        try:
            request_body = await self._read_choice(request, [*ability_functions])
            display_name, description, abilities = await ability_functions[request_body['index']](request_body, await self._get_access(request))
        except LayerError as e:
            return self._refuse(str(e))

        layer = self._get_layer_boilerplate(name=display_name, description=description)
        for ability in abilities:
            technique = dict(
                techniqueID=ability['technique_id'],
                tactic=ability['tactic'],
                score=1,
                color='',
                comment='',
                enabled=True,
                showSubtechniques=False
            )
            layer['techniques'].append(technique)

        return web.json_response(layer)

    @staticmethod
    async def _read_choice(request, choices):
        """
        Read from the JSON of a request what the layer is made of
        :param request:
        :param choices: the values that index can have
        :return: the request, a dictionary with one of the choices as its index
        :raises LayerError: there is no such choice in the request
        """
        try:
            choice = json.loads(await request.read())
        except (ValueError, RecursionError) as e:
            raise LayerError('The request is not valid JSON.') from e
        if not isinstance(choice, dict) or choice.get('index') not in choices:
            raise LayerError('The request needs an index, one of: %s.' % ', '.join(choices))
        return choice

    @staticmethod
    def _extract_techniques(request_body):
        techniques = request_body.get('techniques')
        adversary_techniques = set()
        for technique in techniques:
            if technique.get('score', 0) > 0:
                adversary_techniques.add((technique.get('techniqueID'), technique.get('tactic')))
        return adversary_techniques

    async def _build_adversary(self, adversary_techniques, access):
        """Find the abilities for the techniques of a layer.

        :param adversary_techniques: pairs of technique ID and tactic; without a tactic the abilities of every tactic match
        :param access: condition with the access of the caller, see _get_access
        :return: the abilities as a list of dictionaries with an id, each one once, and the list of techniques that have no ability
        """
        atomic_order = []
        unmatched_techniques = []
        for technique_id, tactic in adversary_techniques:
            if tactic:
                abilities = await self.data_svc.locate('abilities', match=dict(technique_id=technique_id,
                                                                               tactic=tactic, **access))
            else:
                abilities = await self.data_svc.locate('abilities', match=dict(technique_id=technique_id, **access))

            if not abilities:
                unmatched_techniques.append(dict(technique_id=technique_id, tactic=tactic))
            for ab in abilities:
                ability = dict(id=ab.ability_id)
                if ability not in atomic_order:
                    atomic_order.append(ability)
        return atomic_order, unmatched_techniques

    @staticmethod
    async def _read_layer(request):
        """
        Read the layer from the file in the form of a request
        :param request:
        :return: the layer, a dictionary with a list of techniques
        :raises LayerError: there is no layer in the request
        """
        if not request.content_type.startswith('multipart/'):
            raise LayerError('Send the layer file in a form.')
        body = bytes()
        try:
            reader = await request.multipart()
            while True:
                field = await reader.next()
                if not field:
                    break
                while True:
                    chunk = await field.read_chunk()
                    if not chunk:
                        break
                    body += chunk
        except ValueError as e:
            raise LayerError('The form with the layer file is not complete.') from e
        try:
            layer = json.loads(body)
        except UnicodeDecodeError as e:
            raise LayerError('The layer file is not text in UTF-8.') from e
        except (ValueError, RecursionError) as e:
            raise LayerError('The layer file is not valid JSON.') from e
        techniques = layer.get('techniques') if isinstance(layer, dict) else None
        if not isinstance(techniques, list) or not all(isinstance(technique, dict) for technique in techniques):
            raise LayerError('The layer file has no list of techniques.')
        return layer

    @staticmethod
    def _refuse(reason):
        """Return the answer for a request that cannot be used: status 400, with the reason as its error."""
        return web.json_response(dict(error=reason), status=400)

    async def create_adversary_from_layer(self, request):
        """
        Takes a layer file and generates an adversary that matches the selected tactics and techniques.
        Adversary will be constructed into a single atomic list of techniques. It belongs to the caller's team and has
        the abilities that this team can use
        :param request:
        :return:
        """
        try:
            request_body = await self._read_layer(request)
        except LayerError as e:
            return self._refuse(str(e))
        try:
            adversary_data = dict(id=str(uuid.uuid4()),
                                  name=request_body.get('name'),
                                  description=request_body.get('description', '') + ' (created by compass)')
            access = await self._get_access(request)
            adversary_techniques = self._extract_techniques(request_body)
            adversary_data['atomic_ordering'], unmatched_techniques = await self._build_adversary(adversary_techniques, access)
            adversary = await self.rest_svc.persist_adversary(access, adversary_data)
            if adversary:
                return web.json_response(dict(unmatched_techniques=sorted(unmatched_techniques, key=lambda x: (x['tactic'] or '', x['technique_id'] or '')),
                                              name=request_body.get('name'),
                                              description=request_body.get('description')))
        except Exception:
            self.log.exception('No adversary was created from a layer file')
            return self._refuse('No adversary could be created from the layer file. The server log shows the reason.')
