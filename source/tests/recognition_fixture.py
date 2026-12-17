def fixture_recognition():
    return dict(version=2,regions=[dict(id='visible',box=[0,0,1,1],observation='Fixture-visible region',certainty='observed')],transfer_rules=[dict(region_ids=['visible'],principle='Fixture contrast',applies_to='Fixture test',avoid='No inferred user taste')],limitations=[])
