import base64
import unittest

from data_gateway.artifact_contract import ArtifactMetadata, ArtifactChunk


def metadata():
    return {'artifact_id':'a'*32,'name':'part.csv','media_type':'text/csv','size_bytes':4,
            'sha256':'b'*64,'created_at':100,'expires_at':200,'provenance':{}}


class ArtifactContractTests(unittest.TestCase):
    def test_valid_chunk_and_end_of_file(self):
        first=ArtifactChunk(**metadata(),offset=0,data_base64=base64.b64encode(b'ab').decode(),next_offset=2)
        self.assertEqual(first.contract_version,1)
        ArtifactChunk(**metadata(),offset=2,data_base64=base64.b64encode(b'cd').decode(),next_offset=None)
        ArtifactChunk(**metadata(),offset=4,data_base64='',next_offset=None)

    def test_malformed_or_inconsistent_download_is_rejected(self):
        for patch in ({'data_base64':'!!!'}, {'offset':5}, {'next_offset':3},
                      {'next_offset':None}, {'data_base64':''}, {'offset':-1}):
            document={**metadata(),'offset':0,'data_base64':'YWI=','next_offset':2,**patch}
            with self.subTest(patch=patch), self.assertRaises(ValueError):ArtifactChunk(**document)

    def test_invalid_metadata_is_rejected(self):
        for patch in ({'expires_at':99},{'sha256':'invalid'},{'size_bytes':-1},
                      {'size_bytes':True},{'artifact_id':'../private'},{'name':'../private'}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):ArtifactMetadata(**{**metadata(),**patch})
