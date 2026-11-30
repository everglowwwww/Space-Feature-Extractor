"""Review plotting must retain classification, grouping and uncertainty."""
import copy
import sys
import unittest
from pathlib import Path
from shapely.geometry import box,mapping
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from dxf_review_plot import scene

class SceneTests(unittest.TestCase):
    def example(self):
        a,b,c=box(0,0,1,1),box(1,0,2,1),box(3,0,3.5,.5)
        return {'entities':[{'handle':h,'parts':[{'role':r,'geometry':mapping(g)}]}
                            for h,g,r in [('A',a,'seating'),('B',b,'seating'),('C',c,'seating'),('D',c,'ignore')]],
                'furniture_objects':[{'id':'sofa-group','handles':['A','B'],'role':'sofa','footprint':mapping(a.union(b))},
                                     {'id':'chair-C','handles':['C'],'role':'chair','footprint':mapping(c)}],
                'features':{'net_area_m2':10},'net_polygon':mapping(box(-1,-1,4,1))}

    def test_final_roles_grouped_labels_and_ignored_details(self):
        data=self.example();before=copy.deepcopy(data)
        strokes,labels,links,selected=scene(data)
        self.assertEqual([r for _,r in strokes],['sofa','sofa','chair'])
        self.assertEqual({x[0] for x in labels},{'C','G01'})
        self.assertEqual(links,['G01 = A + B'])
        self.assertIsNotNone(selected)
        self.assertEqual(data,before)

    def test_unconfirmed_area_never_filled_even_with_candidate(self):
        data=self.example();data['features']['net_area_m2']=None
        self.assertIsNone(scene(data)[3])

if __name__=='__main__':unittest.main()
